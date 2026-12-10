"""Aggregate per-site account gates into ordered user attention cards."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy.orm import Session

from makerhub.accounts.gates import GateKind, GateState, get_gate
from makerhub.accounts.models import AccountGate
from makerhub.sites.profiles import SiteKey, all_sites
from makerhub.verification.sessions import find_target
from makerhub.verification.viewer import probe_embeddable

if TYPE_CHECKING:
    from makerhub.browser.gateway import BrowserGateway

CardType = Literal["captcha", "viewer", "info"]

_GATE_KINDS: tuple[GateKind, ...] = ("three_mf", "browse")
_CARD_ORDER: tuple[CardType, ...] = ("captcha", "viewer", "info")
_DIRECT_CARD_MAP: dict[GateState, CardType] = {
    GateState.cloudflare_challenge: "viewer",
    GateState.auth_expired: "viewer",
    GateState.rate_limited: "info",
    GateState.rechecking: "info",
}


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    else:
        dt = dt.astimezone(UTC)
    return dt.isoformat()


@dataclass(frozen=True)
class AttentionItem:
    """User-facing attention card aggregated from a site's account gates."""

    key: str
    site: SiteKey
    site_label: str
    card: CardType
    kinds: tuple[GateKind, ...]
    state: GateState
    reason_code: str | None
    viewer_path: str | None
    embeddable: bool | None
    retry_at: datetime | None
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        """Serialize the attention item into a JSON-safe dictionary."""
        return {
            "key": self.key,
            "site": self.site,
            "site_label": self.site_label,
            "card": self.card,
            "kinds": list(self.kinds),
            "state": self.state.value,
            "reason_code": self.reason_code,
            "viewer_path": self.viewer_path,
            "embeddable": self.embeddable,
            "retry_at": _iso_utc(self.retry_at),
            "updated_at": _iso_utc(self.updated_at),
        }


def _card_for_state(state: GateState, verif_card: CardType | None) -> CardType | None:
    if state is GateState.verification_required:
        return verif_card
    return _DIRECT_CARD_MAP.get(state)


def _normalize_viewer_url(raw: str | None) -> str | None:
    if not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    return trimmed or None


def list_attention(
    session: Session,
    *,
    gateway: BrowserGateway,
    embeddable: Callable[[str], bool | None] = probe_embeddable,
) -> list[AttentionItem]:
    """Build ordered attention cards across all sites from current account gates."""
    items: list[AttentionItem] = []

    for profile in all_sites():
        gates = [(kind, get_gate(session, profile.key, kind)) for kind in _GATE_KINDS]
        verif_kinds = tuple(
            kind
            for kind, gate in gates
            if GateState(gate.state) is GateState.verification_required
        )
        verif_card: CardType | None = None
        if verif_kinds:
            verif_card = (
                "captcha"
                if find_target(session, profile.key, verif_kinds) is not None
                else "viewer"
            )

        grouped: dict[CardType, list[tuple[GateKind, AccountGate, GateState]]] = {}
        for kind, gate in gates:
            state = GateState(gate.state)
            card = _card_for_state(state, verif_card)
            if card is None:
                continue
            grouped.setdefault(card, []).append((kind, gate, state))

        if not grouped:
            continue

        viewer_url = _normalize_viewer_url(gateway.viewer_url(profile.key))
        viewer_path = f"/api/verification/{profile.key}/viewer" if viewer_url is not None else None
        viewer_embeddable = (
            embeddable(viewer_url)
            if ("viewer" in grouped and viewer_url is not None)
            else None
        )

        for card in _CARD_ORDER:
            entries = grouped.get(card)
            if not entries:
                continue
            _, _, first_state = entries[0]
            kinds = tuple(kind for kind, _, _ in entries)
            reason_code = next(
                (gate.reason_code for _, gate, _ in entries if gate.reason_code is not None),
                None,
            )
            retries = [gate.retry_at for _, gate, _ in entries if gate.retry_at is not None]
            retry_at = min(retries) if retries else None
            updated_at = max(gate.updated_at for _, gate, _ in entries)
            items.append(
                AttentionItem(
                    key=f"{profile.key}:{card}",
                    site=profile.key,
                    site_label=profile.label,
                    card=card,
                    kinds=kinds,
                    state=first_state,
                    reason_code=reason_code,
                    viewer_path=viewer_path,
                    embeddable=viewer_embeddable if card == "viewer" else None,
                    retry_at=retry_at,
                    updated_at=updated_at,
                )
            )

    return items
