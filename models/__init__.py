"""
AI Models Package

This package contains all AI processing models for the platform.

This repo ships only the shared pieces (``BaseAIModel``, the registry). Each
model's ``<name>_model.py`` lives in its own repo
(AIMLab-UBC/aim-inference-worker-<name>) and is copied into ``/app/models`` of
that worker's image, so concrete models are imported lazily:
``from models import DeepLIIFModel`` resolves on use, in an image that has it.
"""

from models.base_model import BaseAIModel
from models.model_registry import ModelRegistry, model_registry

_LAZY = {
    'DeepLIIFModel': ('models.deepliif_model', 'DeepLIIFModel'),
    'ECCancerModel': ('models.ec_cancer_model', 'ECCancerModel'),
    'HoVerNetModel': ('models.hovernet_model', 'HoVerNetModel'),
    'PDACModel': ('models.pdac_model', 'PDACModel'),
    'PatchClassifierModel': ('models.patch_classifier_model', 'PatchClassifierModel'),
}


def __getattr__(name):
    try:
        module_name, attr = _LAZY[name]
    except KeyError:
        raise AttributeError(f"module 'models' has no attribute {name!r}") from None
    import importlib

    return getattr(importlib.import_module(module_name), attr)


__all__ = [
    'BaseAIModel',
    'ModelRegistry',
    'model_registry',
    *_LAZY.keys(),
]
