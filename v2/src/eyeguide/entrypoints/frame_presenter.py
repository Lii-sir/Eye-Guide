"""API 与离线回放共用的结果呈现；复用同一套 V2 DTO 和无效结果约束。"""

from dataclasses import asdict
from uuid import UUID

from eyeguide.contracts.models import BlindRoad, DepthObservation, Detection, FrameResult, RelativeDepthRegion, RiskAssessment, SpeechDirective
from eyeguide.domain.session import FrameOutput


def frame_result_message(output: FrameOutput, session_id: UUID, connection_id: UUID) -> FrameResult:
    result = output.result
    status = result.status if result.status in ("ok", "expired", "unavailable") else "unavailable"
    valid = status == "ok"
    depth = None
    if result.depth is not None:
        source = result.depth
        depth = DepthObservation(status=source.status if valid else "unavailable" if status == "unavailable" else "unknown",
            width=source.width, height=source.height,
            regions=[RelativeDepthRegion(detection_index=r.detection_index, relative_depth=r.relative_depth)
                     for r in source.regions] if valid and source.status == "ok" else [])
    return FrameResult(
        type="frame.result", protocol_version="2.0", session_id=session_id, connection_id=connection_id,
        seq=output.job.seq, frame_id=UUID(output.job.frame_id), captured_elapsed_ms=output.job.client_ts_ms,
        status=status,  # type: ignore[arg-type]
        server_processing_ms=output.infer_delay_ms,
        hazard_level=result.hazard_level if valid else "unknown",  # type: ignore[arg-type]
        detections=[Detection.model_validate(asdict(item)) for item in result.detections[:100]] if valid else [],
        blind_road=(BlindRoad(status=result.blind_road.status, direction=result.blind_road.direction,
                             blocked=result.blind_road.blocked) if valid else
                    BlindRoad(status="unavailable", direction="unknown", blocked=None)),
        speech=SpeechDirective.model_validate(asdict(result.speech)) if valid and result.speech is not None else None,
        depth=depth,
        risk=RiskAssessment.model_validate(asdict(result.risk)) if result.risk is not None else None,
    )
