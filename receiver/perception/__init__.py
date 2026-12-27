"""LastPixel receiver-side perception abstractions and safe input validation."""
from .bbox_utils import bbox_iou, contains_bbox, map_bbox_to_frame, validate_bbox_norm
from .engine import PerceptionEngine
from .input_validation import VisualInputError, validate_region_packet, validate_thumbnail
from .ocr_client import NullOCRClient, OCRClient
from .schemas import Observation, PerceptionRequest, PerceptionResult, VisualInput
from .vlm_client import NullVLMClient, VLMClient

__all__ = [
    "Observation", "PerceptionEngine", "PerceptionRequest", "PerceptionResult", "VisualInput",
    "VisualInputError", "VLMClient", "OCRClient", "NullVLMClient", "NullOCRClient",
    "validate_region_packet", "validate_thumbnail", "validate_bbox_norm", "contains_bbox",
    "map_bbox_to_frame", "bbox_iou",
]
