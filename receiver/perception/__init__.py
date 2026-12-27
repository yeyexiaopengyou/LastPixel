"""LastPixel receiver-side perception abstractions and safe input validation."""
from .bbox_utils import bbox_iou, contains_bbox, map_bbox_to_frame, validate_bbox_norm
from .bootstrap import (
    PerceptionConfigError,
    build_perception_engine,
    create_ocr_client,
    create_vlm_client,
    describe_perception_config,
    load_environment,
)
from .engine import PerceptionEngine
from .input_validation import VisualInputError, validate_region_packet, validate_thumbnail
from .locator import ThumbnailVLMLocator
from .ocr_client import (
    NullOCRClient,
    OCRClient,
    OCRClientError,
    OpenAICompatibleOCRClient,
    RapidOCRClient,
)
from .reveal import ABSTAINED, ANSWERED, abstention_message, final_reveal_payload
from .schemas import Observation, PerceptionRequest, PerceptionResult, VisualInput
from .vlm_client import (
    NullVLMClient,
    OpenAICompatibleVLMClient,
    VLMClient,
    VLMClientError,
    check_ollama_vision,
)

__all__ = [
    "Observation", "PerceptionEngine", "PerceptionRequest", "PerceptionResult", "VisualInput",
    "VisualInputError", "VLMClient", "OCRClient", "NullVLMClient", "NullOCRClient",
    "OpenAICompatibleVLMClient", "VLMClientError", "OpenAICompatibleOCRClient", "OCRClientError",
    "RapidOCRClient", "PerceptionConfigError", "build_perception_engine", "create_vlm_client",
    "create_ocr_client", "describe_perception_config", "load_environment", "check_ollama_vision",
    "ThumbnailVLMLocator",
    "ABSTAINED", "ANSWERED", "abstention_message", "final_reveal_payload",
    "validate_region_packet", "validate_thumbnail", "validate_bbox_norm", "contains_bbox",
    "map_bbox_to_frame", "bbox_iou",
]
