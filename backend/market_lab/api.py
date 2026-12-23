from .hilega_production_workspace_v1 import router as production_workspace_router, workspace_lifespan
from .operational_readiness_v1 import router as operational_readiness_router
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Query
from .hilega_pcr_context_v1 import router as hilega_pcr_context_router
from .nifty_three_strike_oi_api_v1 import router as nifty_three_strike_oi_router
from .historical_replay_data_api_v1 import router as historical_replay_data_router
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .domain import ForwardLookupConfig, PCRChangeBucketConfig, PCRConfig, PatternEvidenceReport, RecordedSessionInventoryReport, SessionAnalysisObservation
from .multi_session_evidence import build_compatible_pattern_evidence, collect_compatible_session_analysis
from .recorded_session_inventory import recorded_session_inventory
from .live_shadow_ui_v1 import router as live_shadow_router
from .hilega_milega_live_shadow_ui_v1 import router as hilega_milega_live_shadow_router
from .midpoint_strategy.live_shadow_ui import router as midpoint_strategy_live_shadow_router
from .hilega_directional_live_shadow_ui_v1 import router as hilega_directional_live_shadow_router
from .hilega_upstox_sandbox_dashboard_v1 import router as hilega_upstox_sandbox_dashboard_router
from .hilega_manual_exit_api_v1 import router as hilega_manual_exit_router
from .hilega_vwap_audit_api_v1 import router as hilega_vwap_audit_router
from .hilega_strike_observation_api_v1 import router as hilega_strike_observation_router
from .pattern_statistics import calculate_pattern_statistics
from .pattern_evidence import build_pattern_evidence
from .storage import (
    Configuration,
    Control,
    Health,
    Observation,
    active_config,
    backfill_pcr_history,
    initialize,
    make_engine,
    replay,
    session_analysis_results,
    strike_positioning_results,
    trend_results,
    utc_now,
)


from .historical_replay_ui_api_v1 import router as historical_replay_router
from .hilega_historical_ui_api_v1 import router as hilega_historical_router
from .hilega_directional_candle_ui_v1 import router as hilega_directional_candle_router
from .hilega_directional_historical_ui_v1 import router as hilega_directional_historical_router

from .historical_replay_operations_api_v1 import router as historical_replay_operations_router

from .historical_oi_enrichment_api_v1 import router as historical_oi_enrichment_router

from .live_fixed_session_ui_projection_v1 import attach_fixed_session_trends, load_fixed_anchor_index, project_fixed_session_ui

def create_app(engine=None, historical_gateway_factory=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.engine = engine if engine is not None else make_engine()
        initialize(app.state.engine)
        async with workspace_lifespan():
            yield

    app = FastAPI(title="Market Strategy Lab", version="0.1.0", lifespan=lifespan)
    app.include_router(production_workspace_router)
    app.include_router(operational_readiness_router)
    app.include_router(hilega_pcr_context_router)
    app.include_router(nifty_three_strike_oi_router)
    app.include_router(live_shadow_router)
    app.include_router(hilega_milega_live_shadow_router)
    app.include_router(midpoint_strategy_live_shadow_router)
    app.include_router(hilega_directional_live_shadow_router)
    app.include_router(hilega_upstox_sandbox_dashboard_router)
    app.include_router(hilega_manual_exit_router)
    app.include_router(hilega_vwap_audit_router)
    app.include_router(hilega_strike_observation_router)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver", "34.14.183.73"])
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.middleware("http")
    async def local_mutations(request: Request, call_next):
        if request.method == "POST":
            origin = request.headers.get("origin")
            host = request.headers.get("host")

            explicit_trusted_origins = {
                "http://localhost:5173",
                "http://127.0.0.1:5173",
                "http://localhost:8000",
                "http://127.0.0.1:8000",
                "http://localhost:8123",
                "http://127.0.0.1:8123",
            }

            same_host_origin = False
            if origin and host:
                try:
                    same_host_origin = urlsplit(origin).netloc == host
                except ValueError:
                    same_host_origin = False

            if origin is not None and origin not in explicit_trusted_origins and not same_host_origin:
                return JSONResponse({"detail": "Untrusted origin"}, status_code=403)

        return await call_next(request)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "execution": "not_enabled"}

    @app.get("/api/config-schema")
    def config_schema():
        return PCRConfig.model_json_schema()

    @app.get("/api/state")
    def state(history_limit: int = Query(default=240, ge=1, le=240)):
        with Session(app.state.engine) as session:
            config_id, config, enabled = active_config(session)
            worker = session.get(Health, 1)
            worker_data = dict(worker.payload) if worker else {"state": "not_started"}
            heartbeat = worker_data.get("heartbeat_at")
            age = (
                (datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat)).total_seconds()
                if heartbeat
                else None
            )
            worker_data["heartbeat_age_seconds"] = round(age, 1) if age is not None else None
            worker_data["alive"] = age is not None and age < 45
            rows = session.scalars(
                select(Observation)
                .where(Observation.config_id == config_id)
                .order_by(Observation.id.desc())
                .limit(history_limit)
            ).all()
            count = session.scalar(
                select(func.count()).select_from(Observation).where(Observation.config_id == config_id)
            )
            fixed_anchor_index = load_fixed_anchor_index()
            history = []
            previous_signature = None
            for row in reversed(rows):
                moving = next(r for r in row.evaluation["results"] if r["mode"] == "moving")
                signature = (row.session_date, row.snapshot["expiry"], tuple(moving["contract_keys"]))
                history.append(
                    {
                        "id": row.id,
                        "recorded_at": row.recorded_at,
                        "spot": row.snapshot["spot"],
                        "evaluation": row.evaluation,
                        "range_changed": previous_signature is not None and signature != previous_signature,
                        "fixed_session_ui": project_fixed_session_ui(
                            row.snapshot,
                            row.evaluation,
                            anchor_index=fixed_anchor_index,
                        ),
                    }
                )
                previous_signature = signature
            attach_fixed_session_trends(
                history,
                tolerance_seconds=config.trend_timestamp_tolerance_seconds,
                flat_threshold=config.trend_flat_threshold,
            )
            latest = rows[0] if rows else None
            receipt_age = (
                (datetime.now(timezone.utc) - datetime.fromisoformat(latest.recorded_at)).total_seconds()
                if latest
                else None
            )
            return {
                "config_id": config_id,
                "config": config.model_dump(mode="json"),
                "enabled": enabled,
                "worker": worker_data,
                "history": history,
                "observation_count": count,
                "receipt_age_seconds": round(receipt_age, 1) if receipt_age is not None else None,
                "collection_overdue": bool(
                    enabled
                    and worker_data.get("state") not in {
                        "paused",
                        "outside_session",
                        "not_started",
                        "stopped",
                    }
                    and (
                        receipt_age is None
                        or receipt_age > config.interval_seconds * 2
                    )
                ),
                "execution_enabled": False,
            }

    @app.get("/api/configurations")
    def configurations():
        with Session(app.state.engine) as session:
            return [
                {"id": row.id, "created_at": row.created_at, "config": row.payload}
                for row in session.scalars(select(Configuration).order_by(Configuration.id.desc()))
            ]


    @app.get("/api/research/historical/pcr")
    def historical_pcr_research(
        underlying: str,
        session_date: date,
        expiry: date,
        wings: int = 5,
    ):
        if wings < 0 or wings > 50:
            raise HTTPException(422, "wings must be between 0 and 50")

        gateway = None
        try:
            if historical_gateway_factory is not None:
                gateway = historical_gateway_factory()
            else:
                import os
                from dotenv import load_dotenv

                from .gateways import UpstoxGateway

                load_dotenv(Path(__file__).resolve().parents[2] / ".env")
                gateway = UpstoxGateway(os.getenv("UPSTOX_ACCESS_TOKEN", ""))

            from .historical_research import build_historical_research_session

            return build_historical_research_session(
                gateway, underlying, session_date, expiry, wings
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        except Exception as error:
            from .gateways import GatewayError

            if isinstance(error, GatewayError):
                raise HTTPException(503, str(error)) from None
            raise
        finally:
            if gateway is not None and historical_gateway_factory is None:
                gateway.close()

    @app.get("/api/recorded-session-inventory", response_model=RecordedSessionInventoryReport)
    def recorded_sessions(config_id: int | None = None):
        with Session(app.state.engine) as session:
            try:
                return recorded_session_inventory(session, config_id)
            except ValueError:
                raise HTTPException(404, "Configuration not found") from None

    @app.post("/api/configurations", status_code=201)
    def configure(config: PCRConfig):
        with Session(app.state.engine) as session, session.begin():
            control = session.get(Control, 1)
            if control.enabled:
                raise HTTPException(409, "Pause collection before activating a new configuration.")
            row = Configuration(created_at=utc_now(), payload=config.model_dump(mode="json"))
            session.add(row)
            session.flush()
            control.active_config_id = row.id
            return {
                "config_id": row.id,
                "message": "New version active. Prior observations and anchors retained.",
            }

    class CollectionControl(BaseModel):
        enabled: bool

    @app.post("/api/collection")
    def collection(body: CollectionControl):
        with Session(app.state.engine) as session, session.begin():
            session.get(Control, 1).enabled = body.enabled
        return {"enabled": body.enabled}

    @app.post("/api/maintenance/backfill-pcr-history")
    def backfill_history(config_id: int):
        with Session(app.state.engine) as session, session.begin():
            try:
                return backfill_pcr_history(session, config_id)
            except ValueError:
                raise HTTPException(404, "Configuration not found") from None

    @app.get("/api/observations/{observation_id}")
    def observation(observation_id: int):
        with Session(app.state.engine) as session:
            row = session.get(Observation, observation_id)
            if row is None:
                raise HTTPException(404, "Observation not found")
            return {
                "id": row.id,
                "config_id": row.config_id,
                "recorded_at": row.recorded_at,
                "snapshot": row.snapshot,
                "evaluation": row.evaluation,
                "fixed_session_ui": project_fixed_session_ui(
                    row.snapshot,
                    row.evaluation,
                ),
            }

    @app.post("/api/replay/{config_id}")
    def replay_config(config_id: int):
        try:
            return replay(app.state.engine, config_id)
        except ValueError:
            raise HTTPException(404, "Configuration not found") from None

    @app.get("/api/pcr-trends")
    def pcr_trends(
        config_id: int,
        mode: str | None = None,
        strike: float | None = None,
        limit: int = 240,
    ) -> list[dict]:
        if limit < 1 or limit > 1_000:
            raise HTTPException(422, "limit must be between 1 and 1000")
        with Session(app.state.engine) as session:
            if session.get(Configuration, config_id) is None:
                raise HTTPException(status_code=404, detail="Configuration not found")
            return trend_results(session, config_id, mode=mode, strike=strike, limit=limit)

    @app.get("/api/session-analysis")
    def session_analysis(config_id: int, forward_tolerance_seconds: int = 30) -> list[dict]:
        try:
            forward_config = ForwardLookupConfig(timestamp_tolerance_seconds=forward_tolerance_seconds)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        with Session(app.state.engine) as session:
            try:
                return session_analysis_results(session, config_id, forward_config)
            except ValueError:
                raise HTTPException(404, "Configuration not found") from None

    @app.get("/api/strike-positioning")
    def strike_positioning(
        config_id: int,
        horizon_seconds: int | None = None,
        observation_id: int | None = None,
        center_strike: float | None = None,
        wings: int | None = None,
    ) -> list[dict]:
        with Session(app.state.engine) as session:
            try:
                return strike_positioning_results(
                    session, config_id, horizon_seconds, observation_id, center_strike, wings
                )
            except LookupError:
                raise HTTPException(404, "Observation not found") from None
            except ValueError as error:
                if str(error) == "Configuration not found":
                    raise HTTPException(404, str(error)) from None
                raise HTTPException(422, str(error)) from None

    @app.get("/api/pcr-pattern-statistics")
    def pcr_pattern_statistics(config_id: int):
        with Session(app.state.engine) as session:
            try:
                analysis = session_analysis_results(session, config_id)
            except ValueError:
                raise HTTPException(404, "Configuration not found") from None
        return [report.model_dump(mode="json") for report in calculate_pattern_statistics(
            (SessionAnalysisObservation.model_validate(item) for item in analysis), PCRChangeBucketConfig()
        )]

    @app.get("/api/pcr-pattern-evidence")
    def pcr_pattern_evidence(config_id: int):
        with Session(app.state.engine) as session:
            try: analysis = session_analysis_results(session, config_id)
            except ValueError: raise HTTPException(404, "Configuration not found") from None
        reports = calculate_pattern_statistics((SessionAnalysisObservation.model_validate(item) for item in analysis), PCRChangeBucketConfig())
        return [build_pattern_evidence(report).model_dump(mode="json") for report in reports]

    @app.get("/api/pcr-pattern-evidence/history", response_model=PatternEvidenceReport)
    def pcr_pattern_evidence_history(config_id: int):
        with Session(app.state.engine) as session:
            try:
                history = collect_compatible_session_analysis(session, config_id)
                return build_compatible_pattern_evidence(history)
            except ValueError:
                raise HTTPException(404, "Configuration not found") from None

    @app.get("/api/pcr-trends/latest")
    def latest_pcr_trends(
        config_id: int, mode: str | None = None, panels_only: bool = False
    ) -> list[dict]:
        with Session(app.state.engine) as session:
            if session.get(Configuration, config_id) is None:
                raise HTTPException(404, "Configuration not found")
            return trend_results(
                session, config_id, mode=mode, latest_only=True, limit=500, panels_only=panels_only
            )

    app.include_router(historical_replay_data_router)
    app.include_router(historical_replay_router)
    app.include_router(hilega_historical_router)
    app.include_router(hilega_directional_candle_router)
    app.include_router(hilega_directional_historical_router)

    app.include_router(historical_replay_operations_router)
    app.include_router(historical_oi_enrichment_router)

    # Development uses Vite proxy; built UI can be served by the same local backend.
    # API routes must precede the catch-all dashboard mount.
    from .hilega_rsi_two_route_v1.api import current_session as _hilega_current_replay, previous_session as _hilega_previous_replay, previous_combined_session as _hilega_combined_previous, configuration_session as _hilega_configuration_replay
    _hilega_replay_paths=app.openapi().get('paths', {})
    for _path, _endpoint in (
        ('/api/live-shadow/hilega-rsi-two-route/current-session', _hilega_current_replay),
        ('/api/live-shadow/hilega-rsi-two-route/previous-session', _hilega_previous_replay),
        ('/api/live-shadow/hilega-rsi-two-route/previous-combined-session', _hilega_combined_previous),
        ('/api/live-shadow/hilega-rsi-two-route/configuration-session', _hilega_configuration_replay),
    ):
        if _path not in _hilega_replay_paths:
            app.add_api_route(_path, _endpoint, methods=['GET'])
    app.openapi_schema=None
    from .hilega_e08_shadow_api_v1 import router as _e08_observation_router
    app.include_router(_e08_observation_router, prefix="/api/live-shadow/hilega-rsi-two-route")
    app.openapi_schema=None
    dist = Path("frontend/dist")
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
    return app


app = create_app()

# Combined Hilega: frozen previous-strategy comparison in the existing application.
from .hilega_rsi_two_route_v1.api import previous_session as _hilega_previous_session
if '/api/live-shadow/hilega-rsi-two-route/previous-session' not in app.openapi().get('paths', {}):
    app.add_api_route('/api/live-shadow/hilega-rsi-two-route/previous-session', _hilega_previous_session, methods=['GET'])
    app.openapi_schema=None
