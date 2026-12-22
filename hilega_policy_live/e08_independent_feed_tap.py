"""Optional capture-only NIFTY spot tap on the existing observer stream.

Publisher path: one bounded AF_UNIX datagram, no disk writes, retries, sleep,
REST, extra broker subscription, model calls or execution. Receiver path:
separate process with its own hash-chained tape. Linux only.
"""
from datetime import datetime, date, time, timedelta, timezone
from zoneinfo import ZoneInfo
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import stat
import struct
import time as monotonic_time
import uuid

MODEL = "HILEGA_E08_INDEPENDENT_SPOT_CAPTURE_V1"
MARKER = "E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1"
INSTRUMENT = "NSE_INDEX|Nifty 50"
ZERO = "0"*64
IST = ZoneInfo("Asia/Kolkata")
MAX_PACKET = 4096
MAX_TAPE_BYTES = 256*1024*1024
COMMON = {"model","run_id","pid","seq","kind","publisher_at","epoch","connected",
          "queue_drops","source_skips","send_failures"}
SPOT_KEYS = {"instrument","spot","exchange_at","received_at"}


def now():
    return datetime.now(timezone.utc)


def stamp(value):
    d=datetime.fromisoformat(value) if isinstance(value,str) else value
    if not isinstance(d,datetime) or d.tzinfo is None or d.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return d.astimezone(timezone.utc)


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def socket_path():
    return Path(f"/run/user/{os.getuid()}/hilega-e08c/tap.sock")


def numeric(v):
    if isinstance(v,bool) or not isinstance(v,(str,int,float)):
        raise ValueError("INVALID_SPOT_VALUE")
    out=float(v)
    require(math.isfinite(out) and out>0,"INVALID_SPOT_VALUE")
    return out


def marker_session(raw, at):
    lines=raw.decode("ascii").splitlines()
    require(len(lines)==2 and lines[0]==MARKER and raw==(MARKER+"\n"+lines[1]+"\n").encode(),
            "CAPTURE_MARKER_INVALID")
    day=date.fromisoformat(lines[1])
    require(day.weekday()<5,"REGULAR_WEEKDAY_REQUIRED")
    local=stamp(at).astimezone(IST)
    if not local.date()<=day<=local.date()+timedelta(days=2):
        return None
    if local>datetime.combine(day,time(15,31),IST):
        return None
    return day.isoformat()


class FeedTap:
    """Publisher-side sender. Failed sends are counted, never retried."""
    def __init__(self, destination=None, *, session=None):
        self.path=str(destination or socket_path())
        require(len(os.fsencode(self.path))<108,"SOCKET_PATH_TOO_LONG")
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.run_id=uuid.uuid4().hex
        self.seq=0
        self.send_failures=0
        self.source_skips=0
        self.last_status=-math.inf
        self.closed=False
        self.session=session
        self.expires=(datetime.combine(date.fromisoformat(session),time(15,31),IST)
                      if session is not None else None)

    def summary(self):
        return dict(run_id=self.run_id,sequence=self.seq,send_failures=self.send_failures,
                    source_skips=self.source_skips,capture_only=True,session=self.session,closed=self.closed)

    def _send(self, kind, at, epoch, connected, drops, **extra):
        if self.closed or (self.expires is not None and stamp(at)>self.expires):
            self.close()
            return False
        self.seq+=1
        try:
            row=dict(model=MODEL,run_id=self.run_id,pid=os.getpid(),seq=self.seq,
                     kind=kind,publisher_at=stamp(at).isoformat(),epoch=epoch,
                     connected=connected,queue_drops=drops,source_skips=self.source_skips,
                     send_failures=self.send_failures,**extra)
            raw=canonical(row)
            require(len(raw)<=MAX_PACKET,"OVERSIZE_TAP_PACKET")
            require(self.sock.sendto(raw,self.path)==len(raw),"SHORT_TAP_SEND")
        except Exception:
            # Local socket absence, saturated receiver and decoding errors must
            # never throw into the original policy observation loop.
            self.send_failures+=1
            return False
        return True

    def status(self, at, epoch, connected, drops, *, force=False):
        t=monotonic_time.monotonic()
        if not force and t-self.last_status<1:
            return
        self.last_status=t
        self._send("STATUS",at,epoch,connected,drops)

    def spot(self, feed, receipt, at, message_epoch, epoch, connected, drops):
        if self.closed or (self.expires is not None and stamp(at)>self.expires):
            self.close()
            return False
        try:
            # Never re-label a queued pre-disconnect message as current.
            require(type(message_epoch) is int and message_epoch==epoch and connected is True
                    and receipt is not None,"STREAM_EPOCH_MISMATCH")
            ltpc=feed.get("ltpc") or (feed.get("fullFeed") or {}).get("indexFF",{}).get("ltpc")
            require(isinstance(ltpc,dict),"SPOT_LTPC_MISSING")
            price=numeric(ltpc["ltp"])
            ms=numeric(ltpc["ltt"])
            require(ms.is_integer(),"NONINTEGRAL_EXCHANGE_MILLISECONDS")
            exchange=datetime.fromtimestamp(ms/1000,timezone.utc)
        except Exception:
            self.source_skips+=1
            return False
        return self._send("SPOT",at,epoch,connected,drops,instrument=INSTRUMENT,
                          spot=price,exchange_at=exchange.isoformat(),
                          received_at=stamp(receipt).isoformat())

    def close(self):
        if not self.closed:
            self.closed=True
            self.sock.close()


def validate(raw, pid, uid):
    require(uid==os.getuid() and 0<len(raw)<=MAX_PACKET,"TAP_PEER_OR_PACKET_INVALID")
    r=json.loads(raw)
    require(isinstance(r,dict) and r.get("model")==MODEL and r.get("pid")==pid,
            "TAP_PEER_IDENTITY_MISMATCH")
    kind=r.get("kind")
    require(kind in {"STATUS","SPOT"} and set(r)==COMMON|(SPOT_KEYS if kind=="SPOT" else set()),
            "TAP_FRAME_SCHEMA_INVALID")
    require(isinstance(r["run_id"],str) and re.fullmatch(r"[0-9a-f]{32}",r["run_id"]) is not None,
            "TAP_RUN_ID_INVALID")
    require(all(type(r[k]) is int and r[k]>=0 for k in ("seq","epoch","queue_drops","source_skips","send_failures"))
            and r["seq"]>0 and type(r["pid"]) is int and r["pid"]>0
            and type(r["connected"]) is bool,"TAP_COUNTERS_INVALID")
    stamp(r["publisher_at"])
    if kind=="SPOT":
        require(r["instrument"]==INSTRUMENT and type(r["spot"]) in (int,float),"TAP_INSTRUMENT_INVALID")
        numeric(r["spot"]);stamp(r["exchange_at"]);stamp(r["received_at"])
    return r


class Continuity:
    """Pure receiver continuity analysis of real recorded timestamps."""
    def __init__(self, day):
        self.day=date.fromisoformat(day)
        self.start=datetime.combine(self.day,time(9,15),IST).astimezone(timezone.utc)
        self.end=datetime.combine(self.day,time(15,30),IST).astimezone(timezone.utc)
        self.prior=None
        self.last_spot_price=None
        self.stats=dict(preopen_anchor=False,postclose_anchor=False,conflicting_duplicates=0,frames=0,spots=0,unique_spots=0,duplicates=0,out_of_order=0,
                        stale_spots=0,sequence_gaps=0,run_changes=0,epoch_changes=0,
                        queue_drops=0,source_skips=0,send_failures=0,disconnected_frames=0,
                        invalid_counter_rows=0,clock_errors=0,max_spot_gap_seconds=0.,
                        max_frame_gap_seconds=0.,max_exchange_to_receiver_seconds=0.,
                        first_spot_at=None,last_spot_at=None,first_frame_at=None,last_frame_at=None)

    def observe(self,r,received):
        at=stamp(received);stats=self.stats;previous=self.prior
        in_session=self.start<=at<=self.end
        flags=[]
        if previous:
            p,pt=previous
            if at<pt:
                flags.append("RECEIVER_CLOCK_REGRESSION")
                if in_session:stats["clock_errors"]+=1
            if r["run_id"]!=p["run_id"]:
                flags.append("PUBLISHER_RUN_CHANGED")
                if in_session:stats["run_changes"]+=1
            else:
                if r["seq"]!=p["seq"]+1:
                    flags.append("TAP_SEQUENCE_GAP")
                    if in_session:stats["sequence_gaps"]+=max(1,r["seq"]-p["seq"]-1)
                if r["epoch"]!=p["epoch"]:
                    flags.append("STREAM_EPOCH_CHANGED")
                    if in_session:stats["epoch_changes"]+=1
                for k in ("queue_drops","source_skips","send_failures"):
                    delta=r[k]-p[k]
                    if delta:
                        flags.append(k.upper()+"_CHANGED")
                        if in_session:
                            if delta<0:stats["invalid_counter_rows"]+=1
                            else:stats[k]+=delta
                if r["epoch"]<p["epoch"] or r["seq"]<=p["seq"]:
                    flags.append("COUNTER_REGRESSION")
                    if in_session:stats["invalid_counter_rows"]+=1
            if in_session and pt>=self.start:
                gap=(at-pt).total_seconds()
                stats["max_frame_gap_seconds"]=max(stats["max_frame_gap_seconds"],gap)
        self.prior=(r,at)
        publisher=stamp(r["publisher_at"])
        if not 0<=(at-publisher).total_seconds()<=5:
            flags.append("PUBLISHER_TO_RECEIVER_NOT_FRESH")
            if in_session:stats["clock_errors"]+=1
        if self.start-timedelta(seconds=5)<=at<self.start and r["connected"] and not flags:
            stats["preopen_anchor"]=True
        if self.end<at<=self.end+timedelta(seconds=5) and r["connected"] and not flags:
            stats["postclose_anchor"]=True
        if not in_session:
            return flags
        stats["frames"]+=1
        stats["first_frame_at"]=stats["first_frame_at"] or at.isoformat()
        stats["last_frame_at"]=at.isoformat()
        if not r["connected"]:
            stats["disconnected_frames"]+=1
            flags.append("DISCONNECTED")
        if r["kind"]=="SPOT":
            stats["spots"]+=1
            exchange=stamp(r["exchange_at"]);receipt=stamp(r["received_at"])
            if not (self.start<=exchange<=self.end and
                    0<=(receipt-exchange).total_seconds()<=5 and
                    0<=(publisher-receipt).total_seconds()<=5 and
                    0<=(at-exchange).total_seconds()<=5):
                stats["stale_spots"]+=1;flags.append("SPOT_NOT_FRESH")
                return flags
            lag=(at-exchange).total_seconds()
            stats["max_exchange_to_receiver_seconds"]=max(stats["max_exchange_to_receiver_seconds"],lag)
            last=stamp(stats["last_spot_at"]) if stats["last_spot_at"] else None
            if last and exchange==last:
                stats["duplicates"]+=1
                if r["spot"]!=self.last_spot_price:
                    stats["conflicting_duplicates"]+=1
                    flags.append("CONFLICTING_DUPLICATE_SPOT")
                return flags
            if last and exchange<last:
                stats["out_of_order"]+=1;flags.append("SPOT_OUT_OF_ORDER")
                return flags
            if last:stats["max_spot_gap_seconds"]=max(stats["max_spot_gap_seconds"],(exchange-last).total_seconds())
            stats["unique_spots"]+=1
            self.last_spot_price=r["spot"]
            stats["first_spot_at"]=stats["first_spot_at"] or exchange.isoformat()
            stats["last_spot_at"]=exchange.isoformat()
        return flags

    def result(self):
        s=dict(self.stats)
        start_ok=bool(s["first_spot_at"] and 0<=(stamp(s["first_spot_at"])-self.start).total_seconds()<=5)
        end_ok=bool(s["last_spot_at"] and 0<=(self.end-stamp(s["last_spot_at"])).total_seconds()<=5)
        faults=("stale_spots","out_of_order","conflicting_duplicates","sequence_gaps","run_changes","epoch_changes","queue_drops",
                "source_skips","send_failures","disconnected_frames","invalid_counter_rows","clock_errors")
        s["open_coverage"]=start_ok;s["close_coverage"]=end_ok
        s["strict_full_session_continuity"]=(start_ok and end_ok and s["preopen_anchor"] and s["postclose_anchor"] and not any(s[k] for k in faults)
              and s["max_spot_gap_seconds"]<=5 and s["max_frame_gap_seconds"]<=5)
        return s


def atomic_status(path,value):
    temp=path.with_suffix(".tmp")
    with temp.open("wb") as f:
        f.write(canonical(value)+b"\n");f.flush();os.fsync(f.fileno())
    os.replace(temp,path)


def safe_dir(path):
    path=Path(path)
    require(path.is_absolute() and not any(p.is_symlink() for p in (path,*path.parents)),"UNSAFE_CAPTURE_DIRECTORY")
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    s=path.stat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and s.st_mode&0o077==0,"PRIVATE_CAPTURE_DIRECTORY_REQUIRED")


def sender_is_publisher(pid,repo):
    try:
        raw=Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        return str(repo/"hilega_policy_live/publisher.py").encode() in raw
    except OSError:
        return False


class Capture:
    def __init__(self,output,day,repo,*,destination=None,test_pid=None):
        self.output=Path(output).absolute();self.path=Path(destination or socket_path()).absolute()
        self.repo=Path(repo).resolve();self.test_pid=test_pid
        self.continuity=Continuity(day);self.seq=0;self.previous=ZERO
        self.bytes=0;self.invalid=0;self.last=None;self.stopping=False;self.synced=0
        self.socket=None;self.tape=None;self.socket_identity=None
        safe_dir(self.output);safe_dir(self.path.parent)
        require(not self.path.exists() and not self.path.is_symlink(),"CAPTURE_SOCKET_ALREADY_EXISTS")
        require(len(os.fsencode(str(self.path)))<108,"SOCKET_PATH_TOO_LONG")
        # Never reopen or truncate a prior event tape.
        require(not (self.output/"spot-tape.jsonl").exists(),"CAPTURE_TAPE_ALREADY_EXISTS")
        try:
            self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_PASSCRED,1)
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,256*1024)
            self.socket.bind(str(self.path));os.chmod(self.path,0o600)
            s=self.path.stat();self.socket_identity=(s.st_dev,s.st_ino)
            self.socket.settimeout(.2)
            self.tape=(self.output/"spot-tape.jsonl").open("xb")
        except BaseException:
            self.close()
            raise

    def _append(self,r,at,flags):
        row=dict(model=MODEL,sequence=self.seq+1,previous_hash=self.previous,
                 receiver_received_at=stamp(at).isoformat(),frame=r,continuity_flags=flags)
        h=hashlib.sha256(canonical(row)).hexdigest()
        data=canonical(dict(row,record_hash=h))+b"\n"
        require(self.bytes+len(data)<=MAX_TAPE_BYTES,"CAPTURE_TAPE_RESOURCE_LIMIT")
        require(self.tape.write(data)==len(data),"CAPTURE_SHORT_WRITE")
        self.seq+=1;self.previous=h;self.bytes+=len(data)

    def receive(self):
        try:
            raw,anc,flags,_=self.socket.recvmsg(MAX_PACKET,socket.CMSG_SPACE(struct.calcsize("3i")))
        except socket.timeout:
            return False
        at=now()
        try:
            require(not flags&(socket.MSG_TRUNC|socket.MSG_CTRUNC),"CAPTURE_TRUNCATED_DATAGRAM")
            creds=[struct.unpack("3i",data[:struct.calcsize("3i")]) for level,kind,data in anc
                   if level==socket.SOL_SOCKET and kind==socket.SCM_CREDENTIALS]
            require(len(creds)==1,"CAPTURE_PEER_CREDENTIALS_REQUIRED")
            pid,uid,_=creds[0]
            require((pid==self.test_pid if self.test_pid is not None else sender_is_publisher(pid,self.repo)),
                    "CAPTURE_UNEXPECTED_SENDER")
            r=validate(raw,pid,uid)
        except (ValueError,TypeError,KeyError,UnicodeError,OverflowError,struct.error):
            self.invalid+=1
            return False
        flags=self.continuity.observe(r,at)
        self.last=dict(pid=pid,run_id=r["run_id"],sequence=r["seq"],epoch=r["epoch"],
                       connected=r["connected"],received_at=at.isoformat(),
                       queue_drops=r["queue_drops"],source_skips=r["source_skips"],send_failures=r["send_failures"])
        # Include a lead-in and a minute after cutoff for session-edge proof.
        if self.continuity.start-timedelta(seconds=15)<=at<=self.continuity.end+timedelta(minutes=1):
            self._append(r,at,flags)
        return True

    def report(self,status):
        if self.tape and self.seq!=self.synced:
            self.tape.flush();os.fsync(self.tape.fileno());self.synced=self.seq
        s=self.continuity.result()
        s["strict_full_session_continuity"]=s["strict_full_session_continuity"] and self.invalid==0
        atomic_status(self.output/"capture-status.json",dict(model=MODEL,status=status,
            timestamp=now().isoformat(),pid=os.getpid(),session=str(self.continuity.day),
            socket=str(self.path),sender=self.last,invalid_frames=self.invalid,
            records=self.seq,bytes=self.bytes,tape_hash=self.previous,continuity=s,
            capture_only=True,observation_only=True,execution_enabled=False,
            independent_strategy_enabled=False,broker_orders_sent=False))

    def run(self):
        for sig in (signal.SIGTERM,signal.SIGINT):
            signal.signal(sig,lambda *_:setattr(self,"stopping",True))
        self.report("WAITING_FOR_PUBLISHER")
        status="STOPPED"
        last=monotonic_time.monotonic()
        try:
            while not self.stopping:
                at=now()
                if at>self.continuity.end+timedelta(minutes=1):
                    status="SESSION_CAPTURE_COMPLETE";break
                self.receive()
                if monotonic_time.monotonic()-last>=2:
                    status_now="WAITING_FOR_SESSION" if now()<self.continuity.start else "CAPTURING"
                    self.report(status_now);last=monotonic_time.monotonic()
        except BaseException:
            status="CAPTURE_ERROR";raise
        finally:
            try:self.report(status)
            finally:self.close()

    def close(self):
        if self.tape is not None:
            self.tape.close();self.tape=None
        if self.socket is not None:
            self.socket.close();self.socket=None
        if self.socket_identity:
            try:
                s=self.path.stat()
                if stat.S_ISSOCK(s.st_mode) and (s.st_dev,s.st_ino)==self.socket_identity:
                    self.path.unlink()
            except FileNotFoundError:pass
            self.socket_identity=None


def verify_tape(path,day):
    """Offline re-evaluate exact recorded rows; no ticks are manufactured."""
    c=Continuity(day);prev=ZERO;seq=0
    with Path(path).open("rb") as f:
        for raw in f:
            require(raw.endswith(b"\n"),"CAPTURE_INCOMPLETE_RECORD")
            r=json.loads(raw);h=r.pop("record_hash")
            require(r["model"]==MODEL and r["sequence"]==seq+1 and r["previous_hash"]==prev
                    and hashlib.sha256(canonical(r)).hexdigest()==h,"CAPTURE_CHAIN_INVALID")
            frame=r["frame"]
            validate(canonical(frame),frame["pid"],os.getuid())
            # The first saved lead-in packet can refer to a prior pre-session
            # heartbeat not stored in this session tape. Trading-hour stats
            # are deterministically recomputed from the saved lead-in.
            flags=c.observe(frame,stamp(r["receiver_received_at"]))
            if seq:
                require(flags==r["continuity_flags"],"CAPTURE_CONTINUITY_REPLAY_MISMATCH")
            seq+=1;prev=h
    result=c.result()
    status_file=Path(path).parent/"capture-status.json"
    status=json.loads(status_file.read_text()) if status_file.is_file() else {}
    status_matches=(status.get("model")==MODEL and status.get("session")==day
                    and status.get("records")==seq and status.get("tape_hash")==prev
                    and status.get("status")=="SESSION_CAPTURE_COMPLETE"
                    and status.get("capture_only") is True and status.get("execution_enabled") is False)
    # An independently verified tape is necessary but not sufficient: the
    # final receiver status also proves completion and rejects malformed datagrams.
    clean=status_matches and status.get("invalid_frames")==0
    return dict(model=MODEL,session=day,records=seq,tape_hash=prev,
                continuity=result,capture_status_matches=status_matches,
                invalid_frames=status.get("invalid_frames"),
                qualified_for_continuous_replay=bool(clean and result["strict_full_session_continuity"]),
                capture_only=True,execution_enabled=False,live_activation_authorized=False)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture",action="store_true");p.add_argument("--verify",type=Path)
    p.add_argument("--session",required=True);p.add_argument("--output",type=Path)
    p.add_argument("--repo",type=Path);a=p.parse_args()
    require(bool(a.capture)!=bool(a.verify),"SELECT_CAPTURE_OR_VERIFY")
    os.umask(0o077)
    if a.verify:
        print(json.dumps(verify_tape(a.verify,a.session),indent=2));return
    require(a.output is not None and a.repo is not None,"CAPTURE_PATHS_REQUIRED")
    today=now().astimezone(IST).date()
    d=date.fromisoformat(a.session)
    require(today<=d<=today+timedelta(days=2),"CAPTURE_SESSION_OUT_OF_RANGE")
    c=Capture(a.output,a.session,a.repo)
    c.run()


if __name__=="__main__":
    main()
