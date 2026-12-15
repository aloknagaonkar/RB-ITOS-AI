#!/usr/bin/env python3
"""Research only. Historical selective replay across 180 sessions.
No orders/network/source changes. Reuse frozen candidate generation, not fake quotes.
Historical results are retrospective ATM5 adaptations, not exact H04 parity.
"""
import argparse, csv, hashlib, json, math, traceback
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

IST=ZoneInfo('Asia/Kolkata')
ROOT=Path('data/research/hilega-oi-v1')
FREEZE=ROOT/'frozen-six-regression-v1-20261213T163931180089/freeze_manifest.json'
META=ROOT/'historical-metadata-v2-20261214T140823657574'
H04=ROOT/'historical-resolution-h04-v1-20261214T051341009913'
MIN=timedelta(minutes=1)
COST=100
MODELS={'HE01':(0,0.0),'HE02':(0,0.5),'HE03':(1,0.5)}
# (extra execution minutes, premium points per side). HE01 still deducts COST.
PILOT = [
    ('2025-12-30', '2025-12-29', '2025-12-30'),
    ('2026-01-01', '2025-12-31', '2026-01-06'),
    ('2026-01-05', '2026-01-02', '2026-01-06'),
    ('2026-01-30', '2026-01-29', '2026-02-03'),
    ('2026-03-20', '2026-03-19', '2026-03-24'),
    ('2026-04-17', '2026-04-16', '2026-04-21'),
    ('2026-04-27', '2026-04-24', '2026-04-28'),
    ('2026-05-05', '2026-05-04', '2026-05-05'),
    ('2026-05-07', '2026-05-06', '2026-05-12'),
    ('2026-05-15', '2026-05-14', '2026-05-19'),
    ('2026-05-19', '2026-05-18', '2026-05-19'),
    ('2026-05-21', '2026-05-20', '2026-05-26'),
    ('2026-05-22', '2026-05-21', '2026-05-26'),
    ('2026-06-01', '2026-05-29', '2026-06-02'),
    ('2026-06-02', '2026-06-01', '2026-06-02'),
    ('2026-06-04', '2026-06-03', '2026-06-09'),
    ('2026-06-05', '2026-06-04', '2026-06-09'),
    ('2026-06-11', '2026-06-10', '2026-06-16'),
    ('2026-06-16', '2026-06-15', '2026-06-16'),
    ('2026-06-18', '2026-06-17', '2026-06-23'),
    ('2026-06-22', '2026-06-19', '2026-06-23'),
    ('2026-06-25', '2026-06-24', '2026-06-30'),
    ('2026-06-29', '2026-06-25', '2026-06-30'),
    ('2026-06-30', '2026-06-29', '2026-06-30'),
    ('2026-07-09', '2026-07-08', '2026-07-14'),
    ('2026-07-14', '2026-07-13', '2026-07-14'),
    ('2026-07-16', '2026-07-15', '2026-07-21'),
    ('2026-07-20', '2026-07-17', '2026-07-21'),
    ('2026-07-21', '2026-07-20', '2026-07-21'),
    ('2026-07-28', '2026-07-27', '2026-07-28'),
    ('2026-07-30', '2026-07-29', '2026-08-04'),
    ('2026-08-06', '2026-08-05', '2026-08-11'),
    ('2026-08-10', '2026-08-07', '2026-08-11'),
    ('2026-08-13', '2026-08-12', '2026-08-18'),
    ('2026-08-14', '2026-08-13', '2026-08-18'),
    ('2026-08-17', '2026-08-14', '2026-08-18'),
    ('2026-08-21', '2026-08-20', '2026-08-25'),
    ('2026-08-25', '2026-08-24', '2026-08-25'),
    ('2026-08-27', '2026-08-26', '2026-09-01'),
    ('2026-08-28', '2026-08-27', '2026-09-01'),
    ('2026-09-04', '2026-09-03', '2026-09-08'),
]

EXPANDED = [('2025-12-15', '2025-12-12', '2025-12-16'), ('2025-12-16', '2025-12-15', '2025-12-16'), ('2025-12-19', '2025-12-18', '2025-12-23'), ('2025-12-23', '2025-12-22', '2025-12-23'), ('2025-12-29', '2025-12-26', '2025-12-30'), ('2025-12-30', '2025-12-29', '2025-12-30'), ('2026-01-01', '2025-12-31', '2026-01-06'), ('2026-01-02', '2026-01-01', '2026-01-06'), ('2026-01-05', '2026-01-02', '2026-01-06'), ('2026-01-06', '2026-01-05', '2026-01-06'), ('2026-01-08', '2026-01-07', '2026-01-13'), ('2026-01-09', '2026-01-08', '2026-01-13'), ('2026-01-12', '2026-01-09', '2026-01-13'), ('2026-01-16', '2026-01-14', '2026-01-20'), ('2026-01-20', '2026-01-19', '2026-01-20'), ('2026-01-23', '2026-01-22', '2026-01-27'), ('2026-01-27', '2026-01-23', '2026-01-27'), ('2026-01-29', '2026-01-28', '2026-02-03'), ('2026-01-30', '2026-01-29', '2026-02-03'), ('2026-02-05', '2026-02-04', '2026-02-10'), ('2026-02-06', '2026-02-05', '2026-02-10'), ('2026-02-16', '2026-02-13', '2026-02-17'), ('2026-02-17', '2026-02-16', '2026-02-17'), ('2026-02-23', '2026-02-20', '2026-02-24'), ('2026-02-24', '2026-02-23', '2026-02-24'), ('2026-02-26', '2026-02-25', '2026-03-02'), ('2026-02-27', '2026-02-26', '2026-03-02'), ('2026-03-05', '2026-03-04', '2026-03-10'), ('2026-03-06', '2026-03-05', '2026-03-10'), ('2026-03-16', '2026-03-13', '2026-03-17'), ('2026-03-17', '2026-03-16', '2026-03-17'), ('2026-03-20', '2026-03-19', '2026-03-24'), ('2026-04-06', '2026-04-02', '2026-04-07'), ('2026-04-07', '2026-04-06', '2026-04-07'), ('2026-04-09', '2026-04-08', '2026-04-13'), ('2026-04-10', '2026-04-09', '2026-04-13'), ('2026-04-17', '2026-04-16', '2026-04-21'), ('2026-04-20', '2026-04-17', '2026-04-21'), ('2026-04-21', '2026-04-20', '2026-04-21'), ('2026-04-24', '2026-04-23', '2026-04-28'), ('2026-04-27', '2026-04-24', '2026-04-28'), ('2026-04-28', '2026-04-27', '2026-04-28'), ('2026-05-05', '2026-05-04', '2026-05-05'), ('2026-05-07', '2026-05-06', '2026-05-12'), ('2026-05-08', '2026-05-07', '2026-05-12'), ('2026-05-12', '2026-05-11', '2026-05-12'), ('2026-05-14', '2026-05-13', '2026-05-19'), ('2026-05-15', '2026-05-14', '2026-05-19'), ('2026-05-19', '2026-05-18', '2026-05-19'), ('2026-05-21', '2026-05-20', '2026-05-26'), ('2026-05-22', '2026-05-21', '2026-05-26'), ('2026-05-26', '2026-05-25', '2026-05-26'), ('2026-05-29', '2026-05-27', '2026-06-02'), ('2026-06-01', '2026-05-29', '2026-06-02'), ('2026-06-02', '2026-06-01', '2026-06-02'), ('2026-06-04', '2026-06-03', '2026-06-09'), ('2026-06-05', '2026-06-04', '2026-06-09'), ('2026-06-09', '2026-06-08', '2026-06-09'), ('2026-06-11', '2026-06-10', '2026-06-16'), ('2026-06-16', '2026-06-15', '2026-06-16'), ('2026-06-18', '2026-06-17', '2026-06-23'), ('2026-06-22', '2026-06-19', '2026-06-23'), ('2026-06-23', '2026-06-22', '2026-06-23'), ('2026-06-25', '2026-06-24', '2026-06-30'), ('2026-06-29', '2026-06-25', '2026-06-30'), ('2026-06-30', '2026-06-29', '2026-06-30'), ('2026-07-02', '2026-07-01', '2026-07-07'), ('2026-07-06', '2026-07-03', '2026-07-07'), ('2026-07-07', '2026-07-06', '2026-07-07'), ('2026-07-09', '2026-07-08', '2026-07-14'), ('2026-07-14', '2026-07-13', '2026-07-14'), ('2026-07-16', '2026-07-15', '2026-07-21'), ('2026-07-17', '2026-07-16', '2026-07-21'), ('2026-07-20', '2026-07-17', '2026-07-21'), ('2026-07-21', '2026-07-20', '2026-07-21'), ('2026-07-23', '2026-07-22', '2026-07-28'), ('2026-07-24', '2026-07-23', '2026-07-28'), ('2026-07-27', '2026-07-24', '2026-07-28'), ('2026-07-28', '2026-07-27', '2026-07-28'), ('2026-07-30', '2026-07-29', '2026-08-04'), ('2026-07-31', '2026-07-30', '2026-08-04'), ('2026-08-04', '2026-08-03', '2026-08-04'), ('2026-08-06', '2026-08-05', '2026-08-11'), ('2026-08-07', '2026-08-06', '2026-08-11'), ('2026-08-10', '2026-08-07', '2026-08-11'), ('2026-08-11', '2026-08-10', '2026-08-11'), ('2026-08-13', '2026-08-12', '2026-08-18'), ('2026-08-14', '2026-08-13', '2026-08-18'), ('2026-08-17', '2026-08-14', '2026-08-18'), ('2026-08-18', '2026-08-17', '2026-08-18'), ('2026-08-21', '2026-08-20', '2026-08-25'), ('2026-08-24', '2026-08-21', '2026-08-25'), ('2026-08-25', '2026-08-24', '2026-08-25'), ('2026-08-27', '2026-08-26', '2026-09-01'), ('2026-08-28', '2026-08-27', '2026-09-01'), ('2026-09-01', '2026-08-31', '2026-09-01'), ('2026-09-04', '2026-09-03', '2026-09-08'), ('2026-09-07', '2026-09-04', '2026-09-08'), ('2026-09-08', '2026-09-07', '2026-09-08')]
FULL = [('2025-12-12', '2025-12-11', '2025-12-16'), ('2025-12-15', '2025-12-12', '2025-12-16'), ('2025-12-16', '2025-12-15', '2025-12-16'), ('2025-12-17', '2025-12-16', '2025-12-23'), ('2025-12-18', '2025-12-17', '2025-12-23'), ('2025-12-19', '2025-12-18', '2025-12-23'), ('2025-12-22', '2025-12-19', '2025-12-23'), ('2025-12-23', '2025-12-22', '2025-12-23'), ('2025-12-24', '2025-12-23', '2025-12-30'), ('2025-12-26', '2025-12-24', '2025-12-30'), ('2025-12-29', '2025-12-26', '2025-12-30'), ('2025-12-30', '2025-12-29', '2025-12-30'), ('2025-12-31', '2025-12-30', '2026-01-06'), ('2026-01-01', '2025-12-31', '2026-01-06'), ('2026-01-02', '2026-01-01', '2026-01-06'), ('2026-01-05', '2026-01-02', '2026-01-06'), ('2026-01-06', '2026-01-05', '2026-01-06'), ('2026-01-07', '2026-01-06', '2026-01-13'), ('2026-01-08', '2026-01-07', '2026-01-13'), ('2026-01-09', '2026-01-08', '2026-01-13'), ('2026-01-12', '2026-01-09', '2026-01-13'), ('2026-01-13', '2026-01-12', '2026-01-13'), ('2026-01-14', '2026-01-13', '2026-01-20'), ('2026-01-16', '2026-01-14', '2026-01-20'), ('2026-01-19', '2026-01-16', '2026-01-20'), ('2026-01-20', '2026-01-19', '2026-01-20'), ('2026-01-21', '2026-01-20', '2026-01-27'), ('2026-01-22', '2026-01-21', '2026-01-27'), ('2026-01-23', '2026-01-22', '2026-01-27'), ('2026-01-27', '2026-01-23', '2026-01-27'), ('2026-01-28', '2026-01-27', '2026-02-03'), ('2026-01-29', '2026-01-28', '2026-02-03'), ('2026-01-30', '2026-01-29', '2026-02-03'), ('2026-02-02', '2026-01-30', '2026-02-03'), ('2026-02-03', '2026-02-02', '2026-02-03'), ('2026-02-04', '2026-02-03', '2026-02-10'), ('2026-02-05', '2026-02-04', '2026-02-10'), ('2026-02-06', '2026-02-05', '2026-02-10'), ('2026-02-09', '2026-02-06', '2026-02-10'), ('2026-02-10', '2026-02-09', '2026-02-10'), ('2026-02-12', '2026-02-11', '2026-02-17'), ('2026-02-13', '2026-02-12', '2026-02-17'), ('2026-02-16', '2026-02-13', '2026-02-17'), ('2026-02-17', '2026-02-16', '2026-02-17'), ('2026-02-18', '2026-02-17', '2026-02-24'), ('2026-02-20', '2026-02-19', '2026-02-24'), ('2026-02-23', '2026-02-20', '2026-02-24'), ('2026-02-24', '2026-02-23', '2026-02-24'), ('2026-02-25', '2026-02-24', '2026-03-02'), ('2026-02-26', '2026-02-25', '2026-03-02'), ('2026-02-27', '2026-02-26', '2026-03-02'), ('2026-03-02', '2026-02-27', '2026-03-02'), ('2026-03-04', '2026-03-02', '2026-03-10'), ('2026-03-05', '2026-03-04', '2026-03-10'), ('2026-03-06', '2026-03-05', '2026-03-10'), ('2026-03-09', '2026-03-06', '2026-03-10'), ('2026-03-10', '2026-03-09', '2026-03-10'), ('2026-03-11', '2026-03-10', '2026-03-17'), ('2026-03-12', '2026-03-11', '2026-03-17'), ('2026-03-13', '2026-03-12', '2026-03-17'), ('2026-03-16', '2026-03-13', '2026-03-17'), ('2026-03-17', '2026-03-16', '2026-03-17'), ('2026-03-18', '2026-03-17', '2026-03-24'), ('2026-03-19', '2026-03-18', '2026-03-24'), ('2026-03-20', '2026-03-19', '2026-03-24'), ('2026-03-23', '2026-03-20', '2026-03-24'), ('2026-03-24', '2026-03-23', '2026-03-24'), ('2026-03-25', '2026-03-24', '2026-03-30'), ('2026-03-27', '2026-03-25', '2026-03-30'), ('2026-03-30', '2026-03-27', '2026-03-30'), ('2026-04-01', '2026-03-30', '2026-04-07'), ('2026-04-02', '2026-04-01', '2026-04-07'), ('2026-04-06', '2026-04-02', '2026-04-07'), ('2026-04-07', '2026-04-06', '2026-04-07'), ('2026-04-08', '2026-04-07', '2026-04-13'), ('2026-04-09', '2026-04-08', '2026-04-13'), ('2026-04-10', '2026-04-09', '2026-04-13'), ('2026-04-13', '2026-04-10', '2026-04-13'), ('2026-04-15', '2026-04-13', '2026-04-21'), ('2026-04-16', '2026-04-15', '2026-04-21'), ('2026-04-17', '2026-04-16', '2026-04-21'), ('2026-04-20', '2026-04-17', '2026-04-21'), ('2026-04-21', '2026-04-20', '2026-04-21'), ('2026-04-22', '2026-04-21', '2026-04-28'), ('2026-04-23', '2026-04-22', '2026-04-28'), ('2026-04-24', '2026-04-23', '2026-04-28'), ('2026-04-27', '2026-04-24', '2026-04-28'), ('2026-04-28', '2026-04-27', '2026-04-28'), ('2026-04-29', '2026-04-28', '2026-05-05'), ('2026-04-30', '2026-04-29', '2026-05-05'), ('2026-05-04', '2026-04-30', '2026-05-05'), ('2026-05-05', '2026-05-04', '2026-05-05'), ('2026-05-06', '2026-05-05', '2026-05-12'), ('2026-05-07', '2026-05-06', '2026-05-12'), ('2026-05-08', '2026-05-07', '2026-05-12'), ('2026-05-11', '2026-05-08', '2026-05-12'), ('2026-05-12', '2026-05-11', '2026-05-12'), ('2026-05-13', '2026-05-12', '2026-05-19'), ('2026-05-14', '2026-05-13', '2026-05-19'), ('2026-05-15', '2026-05-14', '2026-05-19'), ('2026-05-18', '2026-05-15', '2026-05-19'), ('2026-05-19', '2026-05-18', '2026-05-19'), ('2026-05-20', '2026-05-19', '2026-05-26'), ('2026-05-21', '2026-05-20', '2026-05-26'), ('2026-05-22', '2026-05-21', '2026-05-26'), ('2026-05-25', '2026-05-22', '2026-05-26'), ('2026-05-26', '2026-05-25', '2026-05-26'), ('2026-05-27', '2026-05-26', '2026-06-02'), ('2026-05-29', '2026-05-27', '2026-06-02'), ('2026-06-01', '2026-05-29', '2026-06-02'), ('2026-06-02', '2026-06-01', '2026-06-02'), ('2026-06-03', '2026-06-02', '2026-06-09'), ('2026-06-04', '2026-06-03', '2026-06-09'), ('2026-06-05', '2026-06-04', '2026-06-09'), ('2026-06-08', '2026-06-05', '2026-06-09'), ('2026-06-09', '2026-06-08', '2026-06-09'), ('2026-06-10', '2026-06-09', '2026-06-16'), ('2026-06-11', '2026-06-10', '2026-06-16'), ('2026-06-12', '2026-06-11', '2026-06-16'), ('2026-06-15', '2026-06-12', '2026-06-16'), ('2026-06-16', '2026-06-15', '2026-06-16'), ('2026-06-17', '2026-06-16', '2026-06-23'), ('2026-06-18', '2026-06-17', '2026-06-23'), ('2026-06-19', '2026-06-18', '2026-06-23'), ('2026-06-22', '2026-06-19', '2026-06-23'), ('2026-06-23', '2026-06-22', '2026-06-23'), ('2026-06-24', '2026-06-23', '2026-06-30'), ('2026-06-25', '2026-06-24', '2026-06-30'), ('2026-06-29', '2026-06-25', '2026-06-30'), ('2026-06-30', '2026-06-29', '2026-06-30'), ('2026-07-01', '2026-06-30', '2026-07-07'), ('2026-07-02', '2026-07-01', '2026-07-07'), ('2026-07-03', '2026-07-02', '2026-07-07'), ('2026-07-06', '2026-07-03', '2026-07-07'), ('2026-07-07', '2026-07-06', '2026-07-07'), ('2026-07-08', '2026-07-07', '2026-07-14'), ('2026-07-09', '2026-07-08', '2026-07-14'), ('2026-07-10', '2026-07-09', '2026-07-14'), ('2026-07-13', '2026-07-10', '2026-07-14'), ('2026-07-14', '2026-07-13', '2026-07-14'), ('2026-07-15', '2026-07-14', '2026-07-21'), ('2026-07-16', '2026-07-15', '2026-07-21'), ('2026-07-17', '2026-07-16', '2026-07-21'), ('2026-07-20', '2026-07-17', '2026-07-21'), ('2026-07-21', '2026-07-20', '2026-07-21'), ('2026-07-22', '2026-07-21', '2026-07-28'), ('2026-07-23', '2026-07-22', '2026-07-28'), ('2026-07-24', '2026-07-23', '2026-07-28'), ('2026-07-27', '2026-07-24', '2026-07-28'), ('2026-07-28', '2026-07-27', '2026-07-28'), ('2026-07-29', '2026-07-28', '2026-08-04'), ('2026-07-30', '2026-07-29', '2026-08-04'), ('2026-07-31', '2026-07-30', '2026-08-04'), ('2026-08-03', '2026-07-31', '2026-08-04'), ('2026-08-04', '2026-08-03', '2026-08-04'), ('2026-08-05', '2026-08-04', '2026-08-11'), ('2026-08-06', '2026-08-05', '2026-08-11'), ('2026-08-07', '2026-08-06', '2026-08-11'), ('2026-08-10', '2026-08-07', '2026-08-11'), ('2026-08-11', '2026-08-10', '2026-08-11'), ('2026-08-12', '2026-08-11', '2026-08-18'), ('2026-08-13', '2026-08-12', '2026-08-18'), ('2026-08-14', '2026-08-13', '2026-08-18'), ('2026-08-17', '2026-08-14', '2026-08-18'), ('2026-08-18', '2026-08-17', '2026-08-18'), ('2026-08-19', '2026-08-18', '2026-08-25'), ('2026-08-20', '2026-08-19', '2026-08-25'), ('2026-08-21', '2026-08-20', '2026-08-25'), ('2026-08-24', '2026-08-21', '2026-08-25'), ('2026-08-25', '2026-08-24', '2026-08-25'), ('2026-08-26', '2026-08-25', '2026-09-01'), ('2026-08-27', '2026-08-26', '2026-09-01'), ('2026-08-28', '2026-08-27', '2026-09-01'), ('2026-08-31', '2026-08-28', '2026-09-01'), ('2026-09-01', '2026-08-31', '2026-09-01'), ('2026-09-02', '2026-09-01', '2026-09-08'), ('2026-09-03', '2026-09-02', '2026-09-08'), ('2026-09-04', '2026-09-03', '2026-09-08'), ('2026-09-07', '2026-09-04', '2026-09-08'), ('2026-09-08', '2026-09-07', '2026-09-08')]
OPENING_99 = frozenset(d for d,_,_ in EXPANDED)
PREVIOUS_COVERAGE = {'2025-12-12': 'PREVIOUS_EXPIRY_MISSING', '2025-12-15': 'OPENING_STRUCTURE_PASS', '2025-12-16': 'OPENING_STRUCTURE_PASS', '2025-12-17': 'PREVIOUS_EXPIRY_MISSING', '2025-12-18': 'PARTIAL_OPENING_STRUCTURE', '2025-12-19': 'OPENING_STRUCTURE_PASS', '2025-12-22': 'PARTIAL_OPENING_STRUCTURE', '2025-12-23': 'OPENING_STRUCTURE_PASS', '2025-12-24': 'PREVIOUS_EXPIRY_MISSING', '2025-12-26': 'PARTIAL_OPENING_STRUCTURE', '2025-12-29': 'OPENING_STRUCTURE_PASS', '2025-12-30': 'OPENING_STRUCTURE_PASS', '2025-12-31': 'PREVIOUS_EXPIRY_MISSING', '2026-01-01': 'OPENING_STRUCTURE_PASS', '2026-01-02': 'OPENING_STRUCTURE_PASS', '2026-01-05': 'OPENING_STRUCTURE_PASS', '2026-01-06': 'OPENING_STRUCTURE_PASS', '2026-01-07': 'PREVIOUS_EXPIRY_MISSING', '2026-01-08': 'OPENING_STRUCTURE_PASS', '2026-01-09': 'OPENING_STRUCTURE_PASS', '2026-01-12': 'OPENING_STRUCTURE_PASS', '2026-01-13': 'PARTIAL_OPENING_STRUCTURE', '2026-01-14': 'PREVIOUS_EXPIRY_MISSING', '2026-01-16': 'OPENING_STRUCTURE_PASS', '2026-01-19': 'PARTIAL_OPENING_STRUCTURE', '2026-01-20': 'OPENING_STRUCTURE_PASS', '2026-01-21': 'PREVIOUS_EXPIRY_MISSING', '2026-01-22': 'PARTIAL_OPENING_STRUCTURE', '2026-01-23': 'OPENING_STRUCTURE_PASS', '2026-01-27': 'OPENING_STRUCTURE_PASS', '2026-01-28': 'PREVIOUS_EXPIRY_MISSING', '2026-01-29': 'OPENING_STRUCTURE_PASS', '2026-01-30': 'OPENING_STRUCTURE_PASS', '2026-02-02': 'PARTIAL_OPENING_STRUCTURE', '2026-02-03': 'PARTIAL_OPENING_STRUCTURE', '2026-02-04': 'PREVIOUS_EXPIRY_MISSING', '2026-02-05': 'OPENING_STRUCTURE_PASS', '2026-02-06': 'OPENING_STRUCTURE_PASS', '2026-02-09': 'PARTIAL_OPENING_STRUCTURE', '2026-02-10': 'PARTIAL_OPENING_STRUCTURE', '2026-02-12': 'PREVIOUS_EXPIRY_MISSING', '2026-02-13': 'PARTIAL_OPENING_STRUCTURE', '2026-02-16': 'OPENING_STRUCTURE_PASS', '2026-02-17': 'OPENING_STRUCTURE_PASS', '2026-02-18': 'PREVIOUS_EXPIRY_MISSING', '2026-02-20': 'PREVIOUS_EXPIRY_MISSING', '2026-02-23': 'OPENING_STRUCTURE_PASS', '2026-02-24': 'OPENING_STRUCTURE_PASS', '2026-02-25': 'PREVIOUS_EXPIRY_MISSING', '2026-02-26': 'OPENING_STRUCTURE_PASS', '2026-02-27': 'OPENING_STRUCTURE_PASS', '2026-03-02': 'PARTIAL_OPENING_STRUCTURE', '2026-03-04': 'PREVIOUS_EXPIRY_MISSING', '2026-03-05': 'OPENING_STRUCTURE_PASS', '2026-03-06': 'OPENING_STRUCTURE_PASS', '2026-03-09': 'PARTIAL_OPENING_STRUCTURE', '2026-03-10': 'PARTIAL_OPENING_STRUCTURE', '2026-03-11': 'PREVIOUS_EXPIRY_MISSING', '2026-03-12': 'PARTIAL_OPENING_STRUCTURE', '2026-03-13': 'PARTIAL_OPENING_STRUCTURE', '2026-03-16': 'OPENING_STRUCTURE_PASS', '2026-03-17': 'OPENING_STRUCTURE_PASS', '2026-03-18': 'PREVIOUS_EXPIRY_MISSING', '2026-03-19': 'PARTIAL_OPENING_STRUCTURE', '2026-03-20': 'OPENING_STRUCTURE_PASS', '2026-03-23': 'PARTIAL_OPENING_STRUCTURE', '2026-03-24': 'PARTIAL_OPENING_STRUCTURE', '2026-03-25': 'PREVIOUS_EXPIRY_MISSING', '2026-03-27': 'PARTIAL_OPENING_STRUCTURE', '2026-03-30': 'PARTIAL_OPENING_STRUCTURE', '2026-04-01': 'PREVIOUS_EXPIRY_MISSING', '2026-04-02': 'PARTIAL_OPENING_STRUCTURE', '2026-04-06': 'OPENING_STRUCTURE_PASS', '2026-04-07': 'OPENING_STRUCTURE_PASS', '2026-04-08': 'PREVIOUS_EXPIRY_MISSING', '2026-04-09': 'OPENING_STRUCTURE_PASS', '2026-04-10': 'OPENING_STRUCTURE_PASS', '2026-04-13': 'PARTIAL_OPENING_STRUCTURE', '2026-04-15': 'PREVIOUS_EXPIRY_MISSING', '2026-04-16': 'PARTIAL_OPENING_STRUCTURE', '2026-04-17': 'OPENING_STRUCTURE_PASS', '2026-04-20': 'OPENING_STRUCTURE_PASS', '2026-04-21': 'OPENING_STRUCTURE_PASS', '2026-04-22': 'PREVIOUS_EXPIRY_MISSING', '2026-04-23': 'PARTIAL_OPENING_STRUCTURE', '2026-04-24': 'OPENING_STRUCTURE_PASS', '2026-04-27': 'OPENING_STRUCTURE_PASS', '2026-04-28': 'OPENING_STRUCTURE_PASS', '2026-04-29': 'PREVIOUS_EXPIRY_MISSING', '2026-04-30': 'PARTIAL_OPENING_STRUCTURE', '2026-05-04': 'PARTIAL_OPENING_STRUCTURE', '2026-05-05': 'OPENING_STRUCTURE_PASS', '2026-05-06': 'PREVIOUS_EXPIRY_MISSING', '2026-05-07': 'OPENING_STRUCTURE_PASS', '2026-05-08': 'OPENING_STRUCTURE_PASS', '2026-05-11': 'PARTIAL_OPENING_STRUCTURE', '2026-05-12': 'OPENING_STRUCTURE_PASS', '2026-05-13': 'PREVIOUS_EXPIRY_MISSING', '2026-05-14': 'OPENING_STRUCTURE_PASS', '2026-05-15': 'OPENING_STRUCTURE_PASS', '2026-05-18': 'PARTIAL_OPENING_STRUCTURE', '2026-05-19': 'OPENING_STRUCTURE_PASS', '2026-05-20': 'PREVIOUS_EXPIRY_MISSING', '2026-05-21': 'OPENING_STRUCTURE_PASS', '2026-05-22': 'OPENING_STRUCTURE_PASS', '2026-05-25': 'PARTIAL_OPENING_STRUCTURE', '2026-05-26': 'OPENING_STRUCTURE_PASS', '2026-05-27': 'PREVIOUS_EXPIRY_MISSING', '2026-05-29': 'OPENING_STRUCTURE_PASS', '2026-06-01': 'OPENING_STRUCTURE_PASS', '2026-06-02': 'OPENING_STRUCTURE_PASS', '2026-06-03': 'PREVIOUS_EXPIRY_MISSING', '2026-06-04': 'OPENING_STRUCTURE_PASS', '2026-06-05': 'OPENING_STRUCTURE_PASS', '2026-06-08': 'PARTIAL_OPENING_STRUCTURE', '2026-06-09': 'OPENING_STRUCTURE_PASS', '2026-06-10': 'PREVIOUS_EXPIRY_MISSING', '2026-06-11': 'OPENING_STRUCTURE_PASS', '2026-06-12': 'PARTIAL_OPENING_STRUCTURE', '2026-06-15': 'PARTIAL_OPENING_STRUCTURE', '2026-06-16': 'OPENING_STRUCTURE_PASS', '2026-06-17': 'PREVIOUS_EXPIRY_MISSING', '2026-06-18': 'OPENING_STRUCTURE_PASS', '2026-06-19': 'PARTIAL_OPENING_STRUCTURE', '2026-06-22': 'OPENING_STRUCTURE_PASS', '2026-06-23': 'OPENING_STRUCTURE_PASS', '2026-06-24': 'PREVIOUS_EXPIRY_MISSING', '2026-06-25': 'OPENING_STRUCTURE_PASS', '2026-06-29': 'OPENING_STRUCTURE_PASS', '2026-06-30': 'OPENING_STRUCTURE_PASS', '2026-07-01': 'PREVIOUS_EXPIRY_MISSING', '2026-07-02': 'OPENING_STRUCTURE_PASS', '2026-07-03': 'PARTIAL_OPENING_STRUCTURE', '2026-07-06': 'OPENING_STRUCTURE_PASS', '2026-07-07': 'OPENING_STRUCTURE_PASS', '2026-07-08': 'PREVIOUS_EXPIRY_MISSING', '2026-07-09': 'OPENING_STRUCTURE_PASS', '2026-07-10': 'PARTIAL_OPENING_STRUCTURE', '2026-07-13': 'PARTIAL_OPENING_STRUCTURE', '2026-07-14': 'OPENING_STRUCTURE_PASS', '2026-07-15': 'PREVIOUS_EXPIRY_MISSING', '2026-07-16': 'OPENING_STRUCTURE_PASS', '2026-07-17': 'OPENING_STRUCTURE_PASS', '2026-07-20': 'OPENING_STRUCTURE_PASS', '2026-07-21': 'OPENING_STRUCTURE_PASS', '2026-07-22': 'PREVIOUS_EXPIRY_MISSING', '2026-07-23': 'OPENING_STRUCTURE_PASS', '2026-07-24': 'OPENING_STRUCTURE_PASS', '2026-07-27': 'OPENING_STRUCTURE_PASS', '2026-07-28': 'OPENING_STRUCTURE_PASS', '2026-07-29': 'PREVIOUS_EXPIRY_MISSING', '2026-07-30': 'OPENING_STRUCTURE_PASS', '2026-07-31': 'OPENING_STRUCTURE_PASS', '2026-08-03': 'PARTIAL_OPENING_STRUCTURE', '2026-08-04': 'OPENING_STRUCTURE_PASS', '2026-08-05': 'PREVIOUS_EXPIRY_MISSING', '2026-08-06': 'OPENING_STRUCTURE_PASS', '2026-08-07': 'OPENING_STRUCTURE_PASS', '2026-08-10': 'OPENING_STRUCTURE_PASS', '2026-08-11': 'OPENING_STRUCTURE_PASS', '2026-08-12': 'PREVIOUS_EXPIRY_MISSING', '2026-08-13': 'OPENING_STRUCTURE_PASS', '2026-08-14': 'OPENING_STRUCTURE_PASS', '2026-08-17': 'OPENING_STRUCTURE_PASS', '2026-08-18': 'OPENING_STRUCTURE_PASS', '2026-08-19': 'PREVIOUS_EXPIRY_MISSING', '2026-08-20': 'PARTIAL_OPENING_STRUCTURE', '2026-08-21': 'OPENING_STRUCTURE_PASS', '2026-08-24': 'OPENING_STRUCTURE_PASS', '2026-08-25': 'OPENING_STRUCTURE_PASS', '2026-08-26': 'PREVIOUS_EXPIRY_MISSING', '2026-08-27': 'OPENING_STRUCTURE_PASS', '2026-08-28': 'OPENING_STRUCTURE_PASS', '2026-08-31': 'PARTIAL_OPENING_STRUCTURE', '2026-09-01': 'OPENING_STRUCTURE_PASS', '2026-09-02': 'PREVIOUS_EXPIRY_MISSING', '2026-09-03': 'PARTIAL_OPENING_STRUCTURE', '2026-09-04': 'OPENING_STRUCTURE_PASS', '2026-09-07': 'OPENING_STRUCTURE_PASS', '2026-09-08': 'OPENING_STRUCTURE_PASS'}
CONTROL_DAYS = frozenset(d for d,_,_ in PILOT)

def dt(x):
    t=datetime.fromisoformat(str(x).replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('NAIVE_TIMESTAMP')
    return t.astimezone(IST)

def read(path):
    with Path(path).open(newline='') as f:return list(csv.DictReader(f))

def write(path,rows):
    rows=list(rows); fields=list(dict.fromkeys(k for r in rows for k in r))
    with Path(path).open('w',newline='') as f:
        if fields:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

def dump(path,obj):Path(path).write_text(json.dumps(obj,indent=2,default=str,allow_nan=False)+'\n')

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def verify():
    hs=json.loads(FREEZE.read_text())['sha256'];assert len(hs)==88
    for p,h in hs.items():assert sha(p)==h,('FROZEN_DRIFT',p)
    print('FROZEN_INTEGRITY_PASS 88',flush=True)

def number(x,positive=False):
    if isinstance(x,bool):raise ValueError('BOOL_NUMBER')
    v=float(x)
    if not math.isfinite(v) or v<0 or (positive and v==0):raise ValueError('BAD_NUMBER')
    return v

def ohlc(r):
    o,h,l,c=(number(r[k],True) for k in ('open','high','low','close'))
    if not l<=min(o,c)<=max(o,c)<=h:raise ValueError('BAD_OHLC')
    return o,h,l,c

def option_open(frame,key,side):
    """Historical open only; no use of current-bar high/low/close or volume for fills."""
    return frame['opens'].get(key)

def simulate_one(signal,frames,clocks,lot_for,price,model='HE01',recorded=False):
    """E08 only. Trigger sampled spot stop/trail, fill on strictly later observation.
    Mandatory scheduled 15:14 exit uses the first available observation in that minute.
    For historical data that is a 15:14 open proxy, not the original subminute bid.
    Missing scheduled entry is rejected, missing exit stays pending until cutoff.
    """
    extra,slip=MODELS[model]; available=dt(signal['available_at']); side=signal['side']
    assert side in ('CE','PE') and len(frames)==len(clocks)
    direction=1 if side=='CE' else -1
    cutoff=available.replace(hour=15,minute=14,second=0,microsecond=0);deadline=cutoff+MIN
    opening=available.replace(hour=9,minute=45,second=0,microsecond=0)
    def reject(reason):return [],Counter({reason:1})
    # Strictly later than evidence availability, even on exact minute boundaries.
    earliest=available+extra*MIN;j=bisect_right(clocks,earliest)
    if j>=len(frames):return reject('NO_NEXT_OBSERVATION')
    e=frames[j];at=e['time']
    if at>=cutoff:return reject('W01_ENTRY_CUTOFF')
    if signal['setup'][3:5]=='05' and at>=opening:return reject('OPENING_CUTOFF')
    if at-earliest>timedelta(seconds=90 if recorded else 60):return reject('ENTRY_DATA_DELAY')
    strikes=[k for k,s in e['catalog'] if s==side]
    if not strikes:return reject('NO_ATM_CONTRACT')
    strike=min(strikes,key=lambda k:(abs(k-e['spot']),k));key=e['catalog'][strike,side]
    quantity=lot_for(e,key)
    if quantity not in (65,75):return reject('UNEXPECTED_LOT_SIZE')
    raw=price(e,key,'BUY')
    if raw is None or raw<=0:return reject('INVALID_ENTRY_QUOTE')
    entry=raw+slip;entry_spot=e['spot'];risk=direction*(entry_spot-float(signal['stop']))
    if risk<=0:return reject('STOP_ALREADY_BREACHED')
    mark=price(e,key,'SELL');peak=worst=(max(0.0,mark-slip)-entry) if mark is not None else 0.0
    mfe=mae=0.0;pending=None;trigger=None;quality=mark is None;last=at
    for m in frames[j+1:]:
        now=m['time']
        if now>=deadline:break
        if now-last>timedelta(seconds=90 if recorded else 60):quality=True
        last=now;move=direction*(m['spot']-entry_spot);mfe=max(mfe,move);mae=min(mae,move)
        mark=price(m,key,'SELL')
        if mark is None or mark<=0:quality=True;mark=None
        else:
            mark=max(0.0,mark-slip);peak=max(peak,mark-entry);worst=min(worst,mark-entry)
        mandatory=now>=cutoff
        if mandatory and pending is None:pending='W01_MANDATORY_EXIT';trigger=cutoff
        # At scheduled cutoff, liquidate even if a delayed stop/trail is pending.
        executable=mandatory or (pending is not None and now>trigger+extra*MIN)
        if executable and mark is not None:
            points=mark-entry;gross=round(points*quantity,2)
            return [dict(**signal,rr='E08',entry_time=at.isoformat(),entry_spot=entry_spot,
                strike=strike,expiry=e['expiry'],instrument_key=key[3] if isinstance(key,tuple) else key,
                quantity=quantity,entry_ask=round(entry,6),entry_price_model=round(entry,6),
                initial_risk_spot=round(risk,2),target_spot=None,exit_time=now.isoformat(),
                exit_spot=m['spot'],exit_bid=round(mark,6),exit_price_model=round(mark,6),
                exit_reason=pending,exit_trigger_at=trigger.isoformat(),nifty_points=round(move,2),
                spot_mfe=round(mfe,2),spot_mae=round(mae,2),premium_points=round(points,6),
                peak_pnl=round(peak*quantity,2),worst_pnl=round(worst*quantity,2),
                giveback=round((peak-points)*quantity,2),gross_pnl=gross,modelled_net_pnl=round(gross-COST,2),
                execution_model=model,entry_delay_seconds=(at-available).total_seconds(),
                exit_delay_seconds=(now-trigger).total_seconds(),
                data_quality='GAP_OR_MISSING_QUOTE' if quality else 'MINUTE_SAMPLED_EXECUTION',
                execution_source='RECORDED_QUOTE_DOWNSAMPLE' if recorded else 'HISTORICAL_CANDLE_OPEN_PROXY')],Counter()
        if pending is None:
            if move<=-risk:pending='STOP_LOSS';trigger=now
            elif mfe>=40 and move<=mfe-20:pending='E08_SPOT_TRAILING';trigger=now
    return reject('MISSING_SESSION_CLOSE_QUOTE')

def resolve_anchor(chain,spot,stored):
    """Accept only exact midpoint ties; never alter spot or stored source."""
    nearest=min(chain,key=lambda k:(abs(k-spot),k))
    if nearest==stored:return nearest,'EXACT'
    if stored in chain and stored-nearest==50 and abs(stored-spot)==abs(nearest-spot)==25:
        return nearest,'MIDPOINT_TIE_LOWER'
    raise ValueError(('NON_TIE_ATM_MISMATCH',spot,stored,nearest))

def selftest():
    start=dt('2026-01-05T09:15:00+05:30');key=('2026-01-06',24000.0,'CE','NSE_FO|1')
    def frames(spots,prices=None,base=start):
        return [dict(time=base+i*MIN,spot=s,catalog={(24000.0,'CE'):key},opens={key:(prices or [100]*len(spots))[i]} if (prices or [100]*len(spots))[i] is not None else {},expiry=key[0]) for i,s in enumerate(spots)]
    def run(fs,signal=None,model='HE01',q=65):
        s=signal or dict(available_at=fs[0]['time'].isoformat(),setup='OI-03_BREAKOUT_RETEST',side='CE',stop=23990)
        return simulate_one(s,fs,[f['time'] for f in fs],lambda f,k:q,option_open,model)
    f=frames([24000,24000,24045,24024,24020]);t,r=run(f);assert not r and t[0]['exit_reason']=='E08_SPOT_TRAILING' and t[0]['entry_time']==f[1]['time'].isoformat() and t[0]['exit_time']==f[4]['time'].isoformat()
    assert t[0]['exit_trigger_at']==f[3]['time'].isoformat() and t[0]['spot_mfe']==45
    t,r=run(frames([24000,24000,23989,23987]),q=75);assert t[0]['quantity']==75 and t[0]['exit_reason']=='STOP_LOSS'
    t,r=run(f,model='HE02');assert t[0]['gross_pnl']==-65 and t[0]['modelled_net_pnl']==-165
    t,r=run(frames([24000,24000,24000,24045,24024,24022,24021]),model='HE03');assert t[0]['entry_delay_seconds']==120 and t[0]['exit_delay_seconds']==120
    t,r=run(frames([24000,24000,23989,23987,23985],[100,100,100,None,95]));assert t[0]['exit_delay_seconds']==120 and t[0]['data_quality']=='GAP_OR_MISSING_QUOTE'
    t,r=run(frames([24000,24000,23989,23987],[100,100,100,None]));assert not t and r['MISSING_SESSION_CLOSE_QUOTE']==1
    t,r=run(f,q=50);assert not t and r['UNEXPECTED_LOT_SIZE']==1
    t,r=run(frames([24000,24000,24000],base=dt('2026-01-05T15:12:00+05:30')));assert t[0]['exit_reason']=='W01_MANDATORY_EXIT' and t[0]['exit_time'].endswith('15:14:00+05:30')
    t,r=run(frames([24000,24000],base=dt('2026-01-05T15:13:00+05:30')));assert r['W01_ENTRY_CUTOFF']==1
    f=frames([24000,24000,24000],base=dt('2026-01-05T09:44:00+05:30'));t,r=run(f,dict(available_at=f[0]['time'].isoformat(),setup='OI-05E',side='CE',stop=23990));assert r['OPENING_CUTOFF']==1
    f=frames([24000,24000,24000],[100,None,100]);t,r=run(f);assert r['INVALID_ENTRY_QUOTE']==1
    assert resolve_anchor({24000:{},24050:{}},24025,24050)==(24000,'MIDPOINT_TIE_LOWER')
    assert resolve_anchor({24000:{},24050:{}},24025,24000)==(24000,'EXACT')
    assert resolve_anchor({24000:{},24050:{}},24026,24050)==(24050,'EXACT')
    for spot,stored in [(24024,24050),(24026,24000),(24025,24100)]:
        try:resolve_anchor({24000:{},24050:{}},spot,stored)
        except ValueError:pass
        else:raise AssertionError('NON_TIE_ACCEPTED')
    print('SELFTEST_PASS 17',flush=True)

def historical_features(signal,snaps,clocks):
    # Minute-based adaptation of frozen feature calculation: no future prices,
    # same fixed-current basket and continuity checks; no manufactured ATM10.
    at=dt(signal['available_at']);i=bisect_right(clocks,at)-1
    r=dict(feature_status='INVALID_SNAPSHOT',feature_snapshot_at='',snapshot_age_seconds='',feature_spot='',feature_atm='')
    for n in (1,3,5,10,15):
        r['status_'+str(n)+'m']='NO_HISTORY'
        for k in ('directional_oi','strike_agreement','directional_move','price_range','trend_efficiency'):r[k+'_'+str(n)+'m']=''
    if i<0 or not snaps[i]['valid'] or (at-clocks[i]).total_seconds()>30:return r
    cur=snaps[i];atm=min(cur['chain'],key=lambda k:(abs(k-cur['spot']),k));ks=[atm+50*j for j in range(-5,6)]
    if not all(k in cur['chain'] for k in ks):return r
    r.update(feature_status='OK',feature_snapshot_at=clocks[i].isoformat(),snapshot_age_seconds=(at-clocks[i]).total_seconds(),feature_spot=cur['spot'],feature_atm=atm)
    direction=1 if signal['side']=='CE' else -1
    for n in (1,3,5,10,15):
        suffix='_'+str(n)+'m';target=at-n*MIN;j=bisect_right(clocks,target)-1
        if j<0:continue
        old=snaps[j]
        if (target-clocks[j]).total_seconds()>30:r['status'+suffix]='STALE_HISTORY';continue
        if any(not x['valid'] for x in snaps[j:i+1]) or old['unit']!=cur['unit'] or old['prev']!=cur['prev'] or any(k not in old['chain'] for k in ks):r['status'+suffix]='CHAIN_DISCONTINUITY';continue
        delta=[direction*((cur['chain'][k]['PE']-old['chain'][k]['PE'])-(cur['chain'][k]['CE']-old['chain'][k]['CE'])) for k in ks]
        prices=[float(x['spot']) for x in snaps[j:i+1]];move=direction*(prices[-1]-prices[0]);path=sum(abs(b-a) for a,b in zip(prices,prices[1:]))
        r['status'+suffix]='OK'
        for k,val in dict(directional_oi=round(sum(delta)/100000,6),strike_agreement=round(100*sum(x>0 for x in delta)/len(delta),2),directional_move=round(move,4),price_range=round(max(prices)-min(prices),4),trend_efficiency=round(move/path if path else 0,6)).items():r[k+suffix]=val
    return r

def feature_selftest():
    start=dt('2026-01-05T09:16:00+05:30');clocks=[start+i*MIN for i in range(7)]
    snaps=[dict(valid=True,unit='u',prev={},spot=24000+i,chain={24000+50*j:dict(CE=100,PE=100+i*100000) for j in range(-5,6)}) for i in range(7)]
    sig=dict(side='CE',available_at=clocks[5].isoformat());r=historical_features(sig,snaps,clocks)
    assert r['directional_oi_5m']==55 and r['directional_move_5m']==5 and r['strike_agreement_5m']==100
    assert r['trend_efficiency_5m']==1 and r['status_10m']=='NO_HISTORY'
    assert historical_features(dict(sig,side='PE'),snaps,clocks)['directional_oi_5m']==-55
    assert historical_features(dict(sig,available_at=(start-MIN).isoformat()),snaps,clocks)['feature_status']=='INVALID_SNAPSHOT'
    snaps[0]['prev']={'changed':1};assert historical_features(sig,snaps,clocks)['status_5m']=='CHAIN_DISCONTINUITY'
    print('FEATURE_SELFTEST_PASS 5',flush=True)

def cohort_for(day):
    return 'STRICT_41' if day in CONTROL_DAYS else 'IDENTITY_58' if day in OPENING_99 else 'IDENTITY_81'

def split_valid_bars(bars):
    parts=[];part=[]
    for b in bars:
        if b.get('observation_id'):part.append(b)
        elif part:parts.append(part);part=[]
    if part:parts.append(part)
    return parts

def gap_endpoints(snaps,interval):
    if interval==1 or all(x['valid'] for x in snaps):return snaps
    result=list(snaps)
    for i in range(interval-1,len(snaps),interval):
        if not all(x['valid'] for x in snaps[i-interval+1:i+1]):result[i]=dict(snaps[i],valid=False)
    return result

def full_manifest_selftest():
    assert len(FULL)==len({d for d,_,_ in FULL})==180
    assert set(EXPANDED)<=set(FULL) and len(set(FULL)-set(EXPANDED))==81
    assert all(date.fromisoformat(p)<date.fromisoformat(d)<=date.fromisoformat(e) for d,p,e in FULL)
    assert Counter(cohort_for(d) for d,_,_ in FULL)=={'STRICT_41':41,'IDENTITY_58':58,'IDENTITY_81':81}
    snaps=[{'valid':True} for _ in range(6)];snaps[1]={'valid':False}
    assert [x['valid'] for x in gap_endpoints(snaps,3)]==[True,False,False,True,True,True] and snaps[2]['valid']
    assert gap_endpoints(snaps,1) is snaps
    bars=[{'observation_id':x} for x in ('1','2','','4','5','')]
    assert [[x['observation_id'] for x in p] for p in split_valid_bars(bars)]==[['1','2'],['4','5']]
    print('FULL_MANIFEST_AND_GAP_SELFTEST_PASS 7',flush=True)

def main(args):
    # Imports only after standalone tests; use installed research files as-is.
    import run_oi_historical_metadata_v2 as md
    import run_oi_expanded_frozen_six_v1 as a
    from market_lab.hilega_rsi_two_route_v1 import calendar
    from market_lab.hilega_rsi_two_route_v1.data import load
    p,t,v,comb=a.p,a.t,a.v,a.comb
    verify(); assert len(PILOT)==41 and len({x[0] for x in PILOT})==41
    out=ROOT/('historical-selective-replay-180-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('OUTPUT',out,flush=True)
    inputs={}
    def track(path):
        path=Path(path);key=str(path)
        if key not in inputs:inputs[key]=sha(path)
        return path
    for path in (Path(__file__),FREEZE,META/'contract_metadata.csv',META/'session_eligibility.csv',META/'summary.json',Path(md.__file__),Path(t.__file__),Path(p.__file__),Path(v.__file__),Path(comb.__file__),Path(t.tf.__file__),Path(t.h.__file__),Path(t.mtf.__file__),Path(t.cov.__file__),Path(t.st.__file__),Path(t.opt.__file__),Path(a.w2.__file__),Path(calendar.__file__)):
        track(path)
    meta=json.loads((META/'summary.json').read_text());assert meta['oi_overlap_matches']==62236 and meta['circular_compatible_sessions']==186
    lots={};lot_sources={}
    for r in read(META/'contract_metadata.csv'):
        k=md.identity(r['expiry'],r['strike'],r['side'],r['instrument_key'])
        if r['resolved_lot'] and r['resolution_status'] in ('DIRECT_AND_CIRCULAR','CIRCULAR_ONLY'):
            q=int(r['resolved_lot']);assert q==md.circular_lot(k[0]);lots[k]=q;lot_sources[k]=r['resolution_status']
    eligible_days=frozenset(r['date'] for r in read(META/'session_eligibility.csv') if r['lot_status']=='CIRCULAR_COMPATIBLE')
    rawfiles=defaultdict(list);posfiles=defaultdict(list)
    for f in Path('data').glob('historical-option-ohlc-cache*/*.json'):
        bits=f.stem.split('__')
        if len(bits)==4:rawfiles[bits[1],bits[2]].append(f)
    for f in Path('data').glob('historical-positioning-cache*/*.json'):
        bits=f.stem.split('__')
        if len(bits)==4:posfiles[bits[1],bits[2]].append(f)
    def locate(files,day,expiry):
        found=files[day,expiry];assert len(found)==1,('SOURCE_NOT_UNIQUE',day,expiry,[str(f) for f in found]);return track(found[0])
    def payload(path,day,expiry):
        obj=json.loads(path.read_text());obj=obj.get('session',obj)
        assert obj['session_date']==day and obj['expiry']==expiry,('SOURCE_IDENTITY',path)
        return obj['rows']
    def option_panel(day,expiry):
        path=locate(rawfiles,day,expiry);bytime=defaultdict(dict);invalid=0
        for r in payload(path,day,expiry):
            try:
                at=dt(r['timestamp']);assert r['session_date']==day and r['expiry']==expiry
                if str(at.date())!=day or at.second or at.microsecond or not '09:15'<=at.strftime('%H:%M')<='15:29':raise ValueError('OUTSIDE')
                k=md.identity(expiry,r['strike'],r['side'],r['instrument_key']);assert k[2] in ('CE','PE') and k[3].startswith('NSE_FO|') and len(k[3].split('|'))==2
                value=(*ohlc(r),number(r['open_interest']))
            except (ValueError,TypeError,KeyError):invalid+=1;continue
            if k in bytime[at] and bytime[at][k]!=value:raise ValueError(('OPTION_SOURCE_CONFLICT',day,at,k))
            bytime[at][k]=value
        return bytime,invalid
    def previous_panel(day,expiry):
        result={};conflict=set()
        def add(k,v):
            if k in result and result[k]!=v:conflict.add(k)
            else:result[k]=v
        for f in rawfiles[day,expiry]:
            for r in payload(track(f),day,expiry):
                try:
                    if dt(r['timestamp'])!=dt(day+'T15:29:00+05:30') or r['session_date']!=day or r['expiry']!=expiry:continue
                    k=md.identity(expiry,r['strike'],r['side'],r['instrument_key']);v=number(r['open_interest'])
                    if k[2] not in ('CE','PE') or len(k[3].split('|'))!=2:continue
                    add(k,v)
                except (ValueError,TypeError,KeyError):continue
        for f in sorted(Path('data/historical-evidence/historical-oi-build',day).glob('positioning*.csv')):
            for r in read(track(f)):
                if r.get('session_date')!=day or r.get('expiry')!=expiry:continue
                try:
                    if dt(r['timestamp'])!=dt(day+'T15:29:00+05:30'):continue
                    for s,pre in [('CE','ce'),('PE','pe')]:
                        if not r.get(pre+'_instrument_key'):continue
                        k=md.identity(expiry,r['strike'],s,r[pre+'_instrument_key'])
                        if len(k[3].split('|'))!=2:continue
                        try:add(k,number(r[pre+'_open_interest']))
                        except (ValueError,TypeError):pass
                except (ValueError,TypeError,KeyError):continue
        for k in conflict:result.pop(k,None)
        return result,len(conflict)
    def price_rows(day):
        d=date.fromisoformat(day);rr=calendar.validate_rows(load(Path.cwd(),d,source=None),d)
        assert len(rr)==375 and all(str(dt(r['timestamp']).date())==day for r in rr)
        # Hash exact normalized inputs actually consumed, independent of loader path.
        return rr
    def prepare(day,previous,expiry,folder):
        assert day in eligible_days, ('SESSION_METADATA_NOT_ELIGIBLE', day)
        start=dt(day+'T09:15:00+05:30');clock=[start+i*MIN for i in range(375)]
        native=price_rows(day);warm0=price_rows(previous);warm=a.w2.trim(warm0)
        assert [dt(r['timestamp']) for r in native]==clock
        dump(folder/'normalized_price_input.json',dict(current=native,previous=warm0,used_previous=warm))
        write(folder/'direct_candles.csv',[dict(r,available_at=(dt(r['timestamp'])+MIN).isoformat()) for r in native])
        raw,invalid=option_panel(day,expiry);prev,conflicts=previous_panel(previous,expiry)
        position=defaultdict(list)
        for r in payload(locate(posfiles,day,expiry),day,expiry):position[dt(r['timestamp'])].append(r)
        assert set(position)==set(clock) and set(raw)==set(clock)
        snaps=[];levels={};frames=[];coverage=[];last_catalog={};anchor_audit=[]
        for i,(at,bar) in enumerate(zip(clock,native)):
            rr=position[at];assert len(rr)==11
            spot=number(rr[0]['spot'],True);atm=number(rr[0]['moving_atm'],True)
            panel=raw[at];bystrike=defaultdict(dict);identities={};prior={}
            for k,values in panel.items():
                pair=(k[1],k[2]);assert pair not in identities,('MULTIPLE_CONTRACTS',day,at,pair)
                identities[pair]=k;bystrike[k[1]][k[2]]=values[4]
            chain={k:dict(pair) for k,pair in bystrike.items() if set(pair)=={'CE','PE'}}
            current={};matched=0
            for r in rr:
                assert r['expiry']==expiry and r['session_date']==day and number(r['spot'],True)==spot and number(r['moving_atm'],True)==atm
                strike=number(r['strike'],True)
                for s,pre in [('CE','ce'),('PE','pe')]:
                    k=md.identity(expiry,strike,s,r[pre+'_instrument_key']);assert k in panel,('ATM5_RAW_MISSING',day,at,k)
                    assert panel[k][4]==number(r[pre+'_open_interest']) and panel[k][3]==number(r[pre+'_close'],True),('ATM5_SOURCE_PARITY',day,at,k)
                    current[strike,s]=k;matched+=int(k in prev)
            assert len(current)==22 and {k for k,s in current}=={atm+50*j for j in range(-5,6)}
            try:canonical,anchor_status=resolve_anchor(chain,spot,atm)
            except ValueError as err:
                anchor_audit.append(dict(date=day,timestamp=at.isoformat(),spot=spot,stored_atm=atm,engine_atm=min(chain,key=lambda k:(abs(k-spot),k)),status='NON_TIE_BLOCKED'))
                write(folder/'anchor_audit.csv',anchor_audit)
                raise ValueError((day,at.isoformat(),str(err))) from err
            if anchor_status!='EXACT':
                anchor_audit.append(dict(date=day,timestamp=at.isoformat(),spot=spot,stored_atm=atm,engine_atm=canonical,status=anchor_status))
                write(folder/'anchor_audit.csv',anchor_audit)
            required={canonical+50*j for j in range(-5,6)}
            canonical_complete=required<=chain.keys()
            canonical_prior=sum(identities.get((strike,side)) in prev for strike in required for side in ('CE','PE'))
            if day in CONTROL_DAYS and (not canonical_complete or canonical_prior!=22):
                raise ValueError(('CANONICAL_ATM5_INCOMPLETE',day,at.isoformat(),canonical,canonical_prior))
            for pair,k in identities.items():
                if pair[0] in chain and k in prev:prior[pair]=(k[3],prev[k])
            # Full available paired raw chain for structure; continuity retains actual
            # previous OI/identity and chain-key equality, never zero-fills missing OI.
            # ATM5 is required here; wider coverage differences remain explicit.
            # For the additional cohort only, verify identity from current raw contracts.
            # The frozen functions compare the `prev` mapping for equality; in this
            # explicitly separate model it is a continuity token, not prior-day OI.
            # Actual prior-day values remain in coverage evidence, never invented.
            strict_valid=matched==22 and canonical_complete and canonical_prior==22
            if day not in CONTROL_DAYS:
                prior={pair:k for pair,k in identities.items() if pair[0] in chain}
            valid=strict_valid if day in CONTROL_DAYS else canonical_complete
            oid=i+1;levels[oid]=chain;snaps.append(dict(at=at+MIN,oid=oid,spot=spot,chain=chain,prev=prior,unit='HISTORICAL_RAW_UNSCALED_PROVISIONAL',valid=valid))
            frames.append(dict(time=at,spot=float(bar['open']),catalog=last_catalog,opens={k:x[0] for k,x in panel.items()},expiry=expiry))
            # Only contracts known from completed previous minute may be selected.
            last_catalog={pair:k for pair,k in identities.items() if pair[0] in chain}
            coverage.append(dict(date=day,boundary=(at+MIN).isoformat(),atm=canonical,stored_atm=atm,anchor_status=anchor_status,canonical_atm5_prior_matched=canonical_prior,paired_strikes=len(chain),prior_contracts=sum(k in prev for pair,k in identities.items() if pair[0] in chain),atm5_prior_matched=matched,strict_prior_valid=strict_valid,valid=valid,canonical_atm5_complete=canonical_complete,missing_canonical_strikes=json.dumps(sorted(required-set(chain))),full_atm10=all(canonical+50*j in chain for j in range(-10,11))))
        write(folder/'coverage.csv',coverage)
        return frames,levels,snaps,warm,start,dict(date=day,expiry=expiry,previous_session=previous,raw_invalid_rows=invalid,previous_conflicts=conflicts,valid_atm5_minutes=sum(x['valid'] for x in coverage),full_atm10_minutes=sum(x['full_atm10'] for x in coverage),warmup_rows=len(warm),midpoint_ties=sum(x['anchor_status']!='EXACT' for x in coverage),price_input_sha256=sha(folder/'normalized_price_input.json'))
    import run_oi_opening_quality_replay_v1 as f
    from decimal import Decimal as D
    v.selftest(); v.load_features()
    freeze=read_json(FREEZE)
    groups={}; templates={}
    for name in ('ORIGINAL_ONLY','EXPANDED_DEV'):
        unique={}
        for r in v.read(v.FEATURE):
            r['actual_tf']=v.dna.normalize(r)
            if r['cohort']!='development' or (name=='ORIGINAL_ONLY' and r['test_id'] not in v.dna.ORIGINAL):continue
            if r['outcome_label']=='WIN' and v.dna.eligible(r)=='ELIGIBLE' and v.dna.complete(r):unique.setdefault(v.dna.event(r),r)
        assert len(unique)==(13 if name=='ORIGINAL_ONLY' else 37)
        templates[name]=list(unique.values())
        for same in (True,False):
            g=defaultdict(list)
            for r in unique.values():g[v.dna.group(r,same)].append(r)
            groups[name,same]=g
    assert templates['ORIGINAL_ONLY']==freeze['similarity_templates']
    cfg={c['id']:c for c in v.CASES}; assert len(cfg)==29
    extra=[v.case('K10R','F12','03','CE',('MODERATE_ALIGNED',)),v.case('K11R','F01','03','CE',('CHOPPY',)),v.case('K12R','F14','04','PE',('MODERATE_ALIGNED',)),v.case('K13R','F11','05','PE',('OTHER',))]
    cfg.update({c['id']:c for c in extra})
    packages={k:(k,) for k in cfg if not k.startswith('K')}
    packages.update({k:rs for k,rs in f.PACKAGES.items() if k.startswith(('C','P'))})
    packages.update(K01=('S08',),K02=('Q01',),K03=('Q04',),K04=('Q06',),K05=('S08','Q01'),K06=('S08','Q06'),K07=('S08','Q01','Q06'),K08=('OCE',),K09=('OPE',),K10=('K10R',),K11=('K11R',),K12=('K12R',),K13=('K13R',),K14=tuple(f.PACKAGES['P05']),K15=('S08','Q01','Q06','K10R','K11R','K12R','K13R'))
    assert len(packages)==60 and len(v.FIDS)==9
    route_fid={k:c['fid'] for k,c in cfg.items()};route_fid.update({k:'F12' for k in f.OPEN_RULES})
    assert all(r in route_fid for routes in packages.values() for r in routes)
    ns,source,original=v.init_engine(out,p.ds.CONTROL[0],'frozen-pilot-template')
    pn,ps,_=v.init_engine(out,p.ds.CONTROL[0],'primary-template')
    old=ROOT/'historical-execution-adapter-v2-20261214T151920498513'
    baseline=read(track(old/'daily.csv'));assert len(baseline)==369
    for mod in (f,v,v.dna,a,p.ex):track(Path(mod.__file__))
    track(v.FEATURE)
    dump(out/'rules.json',dict(packages=packages,filters=cfg,templates=templates,base_ids=v.FIDS,models=MODELS,scope='180-session expansion: 41 strict V2 controls; 58 opening-complete and 81 remaining current-identity continuity adaptations, no prior OI imputation. Gap-aware candidate segmentation for incomplete canonical baskets. Retrospective historical ATM5 adaptations; December development templates intentionally used on earlier dates, NOT chronological OOS. Same V2 execution. Legacy non-E08 base modes blocked, candidate generation retained for E08 selective routes.',feature_policy='Fixed current ATM5 endpoints, V2 continuity guards, minute sampled historical spot path; not recorded ATM10 price feature parity',production_changes=False))
    replay=comb.replay;daily=[];trades=[];decisions=[];preflight=[];blocked=[];features=[];parity=[]
    def save():
        for name,rr in [('daily',daily),('trades',trades),('decisions',decisions),('preflight',preflight),('blocked',blocked),('signal_features',features),('v2_parity',parity)]:write(out/(name+'.csv'),rr)
    ordered=PILOT+[x for x in EXPANDED if x[0] not in CONTROL_DAYS]+[x for x in FULL if x[0] not in OPENING_99]
    selected=ordered[:args.limit] if args.limit else ordered
    write(out/'cohort_manifest.csv',[dict(date=d,previous_session=p,expiry=e,cohort=cohort_for(d),prior_coverage=PREVIOUS_COVERAGE[d]) for d,p,e in selected])
    original_bars_for=p.bars_for; original_primary_replay=p.replay; original_h_signals=t.h.signals; original_candidates=t.tf.candidates; original_aligned=t.aligned
    def valid_parts(bars):
        return split_valid_bars(bars)
    def gap_aligned(ns,start,minutes,snaps,interval,coverage,profile,style):
        # Invalidate higher-timeframe endpoints whenever their own constituent
        # minute window contains a missing canonical OI basket. Keep timestamps.
        adapted=gap_endpoints(snaps,interval)
        return original_aligned(ns,start,minutes,adapted,interval,coverage,profile,style)
    def gap_bars_for(folder,day,snaps,coverage,profile):
        if all(x['valid'] for x in snaps):return original_bars_for(folder,day,snaps,coverage,profile)
        start,minutes=t.minute_input(folder,day)
        bars,_=gap_aligned({},start,minutes,snaps,3,coverage,profile,'COUNT')
        return bars
    def gap_h_signals(ns,bars,combo,mode,lid):
        if all(b.get('observation_id') for b in bars):return original_h_signals(ns,bars,combo,mode,lid)
        signals=[];count=0
        for part in valid_parts(bars):
            ss,n=original_h_signals(ns,part,combo,mode,lid);signals.extend(ss);count+=n
        ns['bars']=bars;ns['signal_bar_by_time']={b['at']:b for b in bars}
        return signals,count
    def gap_primary_replay(ns,source,bars,mode,combo,lid):
        if all(b.get('observation_id') for b in bars):return original_primary_replay(ns,source,bars,mode,combo,lid)
        ss,n=gap_h_signals(ns,bars,combo,mode,lid)
        ts,rs,dec=comb.replay(ns,ss,mode);return ts,rs,dec,n,n-len(ss)
    def gap_candidates(ns,interval,combo,mode):
        bars=ns['bars']
        if all(b.get('observation_id') for b in bars):return original_candidates(ns,interval,combo,mode)
        ss=[]
        for part in valid_parts(bars):
            ns['bars']=part;ss.extend(original_candidates(ns,interval,combo,mode))
        ns['bars']=bars;return ss
    p.bars_for=gap_bars_for;p.replay=gap_primary_replay;t.h.signals=gap_h_signals;t.tf.candidates=gap_candidates;t.aligned=gap_aligned
    for day,previous,expiry in selected:
        folder=out/day;folder.mkdir()
        try:frames,levels,snaps,warm,ready,audit=prepare(day,previous,expiry,folder);preflight.append(audit)
        except Exception as err:
            blocked.append(dict(date=day,test_id='ALL',reason=repr(err),trace=traceback.format_exc()));print('DAY_BLOCKED',day,repr(err),flush=True);traceback.print_exc();save();continue
        clocks=[x['time'] for x in frames];sc=[x['at'] for x in snaps]
        for env in (pn,ns):env.update(DATE=day,PREV_DATE=previous,EXPECTED_EXPIRY=expiry,market=frames,levels=levels,times=clocks)
        pools=defaultdict(list);base={};context={};failed=set();cache={}
        def sim(ss,rr,model):
            assert len(ss)==1 and rr=='E08';sig=ss[0]; token=sig.get('_token'); clean={k:x for k,x in sig.items() if not k.startswith('_')}
            key=(token,model)
            if token is not None and key in cache:tt,rs=cache[key]
            else:
                tt,rs=simulate_one(clean,frames,clocks,lambda frame,key:lots.get(key),option_open,model)
                for tr in tt:
                    kk=md.identity(tr['expiry'],tr['strike'],tr['side'],tr['instrument_key']);tr['lot_source']=lot_sources[kk]
                if token is not None:cache[key]=(tt,rs)
            return [dict(x,**({'source_route':sig['_route']} if '_route' in sig else {})) for x in tt],Counter(rs)
        def capture(env,signals,mode):
            fid=context['fid'];assert fid not in base
            base[fid]=(list(signals),mode)
            # Candidate capture only: no recorded simulator or legacy exits invoked.
            return [],Counter(),[]
        def execute(ident,signals,mode):
            for model in MODELS:
                tt,rs,dd=replay(dict(times=clocks,simulate=lambda ss,rr:sim(ss,rr,model)),signals,mode)
                assert all(dt(x['exit_time'])<dt(y['entry_time']) for x,y in zip(tt,tt[1:]))
                tags=dict(date=day,test_id=ident,model=model)
                daily.append(dict(**tags,signals=len(signals),unresolved=rs.get('MISSING_SESSION_CLOSE_QUOTE',0)+rs.get('NO_VALID_EXIT_QUOTE',0),rejected=json.dumps(dict(rs)),**t.opt.metrics(tt)))
                trades.extend(dict(**tags,**tr) for tr in tt);decisions.extend(dict(**tags,**d) for d in dd)
        comb.replay=capture
        try:
            for label,combo,mode,coverage,profile,lid,_ in p.ex.PACKAGES:
                fid=p.IDS[label];context['fid']=fid
                try:
                    pn['simulate']=pn['_frozen_simulate'];bars=p.bars_for(folder,day,snaps,'ATM5',profile);p.indicators(bars,warm,ready);p.replay(pn,ps,bars,mode,combo,lid)
                    assert fid in base
                except Exception as err:
                    base.pop(fid,None);failed.add(fid);blocked.append(dict(date=day,test_id=fid,reason=repr(err),trace=traceback.format_exc(limit=4)))
            for c in t.CASES:
                if c[0] not in v.FIDS:continue
                fid=c[0];context['fid']=fid
                try:
                    t.run_case(ns,source,(*c[:4],'ATM5',*c[5:]),day,folder,{'date':day},frames,levels,snaps,warm,ready,False,original);assert fid in base
                except Exception as err:
                    base.pop(fid,None);failed.add(fid);blocked.append(dict(date=day,test_id=fid,reason=repr(err),trace=traceback.format_exc(limit=4)))
        finally:comb.replay=replay
        for fid,(ss,mode) in base.items():
            for i,sig in enumerate(ss):
                r=dict(sig,**historical_features(sig,snaps,sc),date=day,test_id=fid);r['entry_tf']=str(sig.get('entry_tf') or '');r['actual_tf']=v.dna.normalize(r)
                r['market_regime']=v.regime(r) if v.base_eligible(r) else 'TIME_INELIGIBLE'
                eligible_routes=[];reasons={}
                for rid,c in cfg.items():
                    if c['fid']!=fid:continue
                    score=None
                    if c['ref'] and v.dna.complete(r) and v.base_eligible(r):
                        candidates=groups[c['ref'],c['same']].get(v.dna.group(r,c['same']),[])
                        if candidates:score=min(v.dna.distance(r,x) for x in candidates)
                    reason=v.filter_reason(c,sig,r,score) if r['feature_status']=='OK' else 'INVALID_HISTORICAL_FEATURE'
                    reasons[rid]=reason or 'ELIGIBLE'
                    if not reason:eligible_routes.append(rid)
                if 'R10' in eligible_routes:eligible_routes.extend(f.opening_filters(sig,r))
                features.append(dict(r,eligible_routes=json.dumps(eligible_routes),filter_reasons=json.dumps(reasons)))
                for rid in eligible_routes:pools[rid].append(dict(sig,_route=rid,_token=f'{fid}:{i}'))
            if mode!='M01':blocked.append(dict(date=day,test_id=fid,reason='LEGACY_EXIT_MODE_NOT_SUPPORTED_BY_E08_ADAPTER'));continue
            execute(fid,ss,mode)
        for ident,routes in packages.items():
            if any(route_fid[r] not in base for r in routes):blocked.append(dict(date=day,test_id=ident,reason='DEPENDENCY_CANDIDATE_FAILURE'));continue
            unique={}
            for rid in routes:
                for sig in pools[rid]:unique.setdefault(sig['_token'],sig)
            execute(ident,list(unique.values()),'M01')
        print('SELECTIVE_DAY',day,'base_candidates',len(base),'completed_cases',sum(r['date']==day for r in daily),'blocked',sum(r['date']==day for r in blocked),flush=True);save()
    # Compare only the unchanged three base routes, including rejection counts.
    current={(r['date'],r['test_id'],r['model']):r for r in read(out/'daily.csv')} if daily else {}
    for r in baseline:
        if r['date'] not in {x[0] for x in selected}:continue
        q=current.get((r['date'],r['test_id'].split('_')[0],r['model']));diff=[] if q is None else [k for k in r if k!='test_id' and r[k]!=q.get(k)]
        parity.append(dict(date=r['date'],test_id=r['test_id'],model=r['model'],status='MISSING' if q is None else 'CHANGED' if diff else 'EXACT',differences=';'.join(diff)))
    ranks=[]
    for ident in sorted({r['test_id'] for r in daily}):
        for model in MODELS:
            dr=[r for r in daily if r['test_id']==ident and r['model']==model];tt=sorted([r for r in trades if r['test_id']==ident and r['model']==model],key=lambda r:dt(r['exit_time']))
            ranks.append(dict(test_id=ident,model=model,sessions=len(dr),active_days=sum(r['trades']>0 for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),unresolved=sum(r['unresolved'] for r in dr),missing_quote_trades=sum(r['data_quality']=='GAP_OR_MISSING_QUOTE' for r in tt),**t.opt.metrics(tt)))
    write(out/'ranked.csv',ranks);save()
    for r in sorted((r for r in ranks if r['model']=='HE02'),key=lambda r:D(r['modelled_net_pnl']),reverse=True):print('MIXED_COHORT_DIAGNOSTIC_RANK',json.dumps(r),flush=True)
    prior=ROOT/'historical-selective-replay-v1-20261214T153408559161'/'daily.csv'
    prior_rows=read(track(prior));assert len(prior_rows)==198, 'V1_FIRST_DAY_REFERENCE_COUNT'
    reference=read(track(ROOT/'historical-selective-replay-v2-20261214T153843471371'/'daily.csv'))
    assert len(reference)==8118
    selected_dates={x[0] for x in selected}
    regression=[dict(date=r['date'],test_id=r['test_id'],model=r['model'],status='MISSING' if (q:=current.get((r['date'],r['test_id'],r['model']))) is None else 'EXACT' if q==r else 'CHANGED') for r in reference if r['date'] in selected_dates]
    write(out/'selective_v2_parity.csv',regression)
    regression_counts=dict(Counter(r['status'] for r in regression))
    print('SELECTIVE_V2_PARITY',json.dumps(regression_counts),flush=True)
    previous98=read(track(ROOT/'historical-selective-replay-99-v1-20261214T162806394165'/'daily.csv'));assert len(previous98)==19404
    parity98=[dict(date=r['date'],test_id=r['test_id'],model=r['model'],status='MISSING' if (q:=current.get((r['date'],r['test_id'],r['model']))) is None else 'EXACT' if q==r else 'CHANGED') for r in previous98 if r['date'] in selected_dates]
    write(out/'selective_99_v1_parity.csv',parity98);counts98=dict(Counter(r['status'] for r in parity98));print('SELECTIVE_99_V1_PARITY',json.dumps(counts98),flush=True)

    cohort_ranks=[]
    for cohort,dates in [('STRICT_41',CONTROL_DAYS),('IDENTITY_58',OPENING_99-CONTROL_DAYS),('IDENTITY_81',selected_dates-OPENING_99)]:
        for ident in sorted({r['test_id'] for r in daily}):
            for model in MODELS:
                dr=[r for r in daily if r['date'] in dates and r['test_id']==ident and r['model']==model]
                if not dr:continue
                tt=sorted([r for r in trades if r['date'] in dates and r['test_id']==ident and r['model']==model],key=lambda r:dt(r['exit_time']))
                cohort_ranks.append(dict(cohort=cohort,test_id=ident,model=model,sessions=len(dr),**t.opt.metrics(tt)))
    write(out/'cohort_ranked.csv',cohort_ranks)
    for r in sorted((r for r in cohort_ranks if r['cohort']!='STRICT_41' and r['model']=='HE02'),key=lambda r:D(r['modelled_net_pnl']),reverse=True):print('EXPANSION_RANK',json.dumps(r),flush=True)
    first_day_parity=Counter('MISSING' if (q:=current.get((r['date'],r['test_id'],r['model']))) is None else 'EXACT' if q==r else 'CHANGED' for r in prior_rows if r['date'] in selected_dates)
    print('V1_FIRST_DAY_PARITY',json.dumps(dict(first_day_parity)),flush=True)
    counts=dict(Counter(r['status'] for r in parity));summary=dict(sessions_requested=len(selected),sessions_prepared=len(preflight),configurations_preserved=69,potential_cases=len(selected)*69*3,completed_cases=len(daily),blocked_strategy_day_records=len(blocked),unresolved_cases=sum(r['unresolved']>0 for r in daily),trades=len(trades),v2_base_parity=counts,output=str(out),chronological_oos=False,v1_first_day_parity=dict(first_day_parity),selective_v2_parity=regression_counts,strict_control_sessions=sum(r['date'] in CONTROL_DAYS for r in preflight),identity_adaptation_sessions=sum(r['date'] not in CONTROL_DAYS for r in preflight),prior_98_parity=counts98,gap_sessions=[r['date'] for r in preflight if r['valid_atm5_minutes']<375],recovered_jan12=sum(r['date']=='2026-01-12' for r in daily)==198)
    dump(out/'source_sha256.json',inputs);assert all(sha(q)==h for q,h in inputs.items()),'INPUT_DRIFT';verify();dump(out/'summary.json',summary)
    print('FINAL_SELECTIVE_SUMMARY',json.dumps(summary),flush=True)
    assert counts.get('EXACT',0)==len(parity),'BASE_REGRESSION_REVIEW_REQUIRED'
    assert regression_counts.get('EXACT',0)==len(regression), 'SELECTIVE_V2_REGRESSION_REVIEW_REQUIRED'
    assert first_day_parity.get('EXACT',0)==len([r for r in prior_rows if r['date'] in selected_dates]), 'V1_FIRST_DAY_REGRESSION_REVIEW_REQUIRED'
    assert counts98.get('EXACT',0)==len(parity98),'EXPANSION_98_REGRESSION_REVIEW_REQUIRED'
    assert len(preflight)==len(selected), 'SESSION_COVERAGE_INCOMPLETE'
    assert len(daily)==len(selected)*66*len(MODELS), 'SELECTIVE_CASE_COVERAGE_REVIEW_REQUIRED'
    print('HISTORICAL_SELECTIVE_REPLAY_180_COMPLETE',flush=True)

def read_json(path):return json.loads(Path(path).read_text())
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--self-test',action='store_true');ap.add_argument('--limit',type=int,default=0,choices=range(181));ap.add_argument('--skip-recorded',action='store_true');args=ap.parse_args()
    selftest();feature_selftest()
    assert len(EXPANDED)==99 and len({d for d,_,_ in EXPANDED})==99
    assert set(PILOT)<=set(EXPANDED) and len(CONTROL_DAYS)==41
    assert len({d for d,_,_ in EXPANDED}-CONTROL_DAYS)==58
    assert all(date.fromisoformat(prev)<date.fromisoformat(day)<=date.fromisoformat(expiry) for day,prev,expiry in EXPANDED)
    print('EXPANSION_MANIFEST_SELFTEST_PASS 4',flush=True)
    full_manifest_selftest()
    if not args.self_test:main(args)
