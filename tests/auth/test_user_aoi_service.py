from unittest.mock import Mock
from types import SimpleNamespace

from app.damapql.config_registry.aoi.base import AOIIdentity, BaseUserAOI, NullUserAOI
from app.damapql.config_registry.aoi.service import UserAOIService


def test_identity_delegates_to_registered_model(monkeypatch):
    user = SimpleNamespace(id=1)
    expected = AOIIdentity("district", 10, "Gujrat")
    model = Mock()
    model.get_user_aoi_identity.return_value = expected
    monkeypatch.setattr(BaseUserAOI, "_implementation", model)
    assert UserAOIService.get_identity(user) == expected
    model.get_user_aoi_identity.assert_called_once_with(user)


def test_missing_identity_is_not_unrestricted(monkeypatch):
    monkeypatch.setattr(BaseUserAOI, "_implementation", BaseUserAOI)
    assert UserAOIService.get_identity(SimpleNamespace(id=1)) == AOIIdentity()


def test_null_implementation_is_unrestricted(monkeypatch):
    monkeypatch.setattr(BaseUserAOI, "_implementation", None)
    assert UserAOIService.get_model() is NullUserAOI
    assert UserAOIService.get_identity(SimpleNamespace(id=1)) == AOIIdentity("unrestricted")
