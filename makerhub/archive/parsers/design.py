"""Pure MakerWorld design payload parser into ``SourceModel``."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from makerhub.archive.parsers.comments import parse_utc_datetime
from makerhub.archive.parsers.common import canonical_model_url, extract_model_id
from makerhub.library.repository import SourceModel
from makerhub.sites.profiles import SiteKey, SiteProfile, get_site

_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")

_PRINT_TIME_KEYS = (
    "printTimeSeconds",
    "print_time_seconds",
    "printingTimeSeconds",
    "printing_time_seconds",
    "estimatedPrintTimeSeconds",
    "estimated_print_time_seconds",
    "durationSeconds",
    "duration_seconds",
    "printTime",
    "print_time",
    "printingTime",
    "printing_time",
    "estimatedPrintTime",
    "estimated_print_time",
    "duration",
)

_FILAMENT_MATERIAL_KEYS = (
    "material",
    "materialName",
    "filamentType",
    "filament_type",
    "type",
    "name",
    "filamentName",
    "filament",
)

_FILAMENT_COLOR_KEYS = (
    "color",
    "hex",
    "colorHex",
    "color_hex",
    "filamentColor",
    "filament_color",
    "materialColor",
    "trayColor",
    "displayColor",
)

_FILAMENT_WEIGHT_KEYS = (
    "weight",
    "weightUsed",
    "weightG",
    "weight_g",
    "usedWeight",
    "used_weight",
    "usedG",
    "used_g",
    "filamentWeight",
    "filamentWeightG",
    "materialWeight",
    "grams",
    "gram",
    "usedGrams",
    "usage",
    "used",
)

_ATTACHMENT_CATEGORY_MAP = {
    "design_guide": "guide",
    "design_bom": "bom",
    "design_other": "other",
}


def _safe_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _coerce_number(value: Any) -> float | None:
    if value in ("", None) or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if number >= 0 else None
    match = _NUMBER_RE.search(str(value).strip().replace(",", ""))
    if not match:
        return None
    try:
        number = float(match.group(0))
    except ValueError:
        return None
    return number if number >= 0 else None


def _round_number(value: Any, digits: int = 2) -> int | float | None:
    number = _coerce_number(value)
    if number is None:
        return None
    rounded = round(number, digits)
    return int(rounded) if float(rounded).is_integer() else rounded


def _first_by_keys(payload: dict[str, Any], keys: tuple[str, ...]) -> Any:
    lowered = {k.lower(): v for k, v in payload.items()}
    for key in keys:
        val = lowered.get(key.lower())
        if val not in ("", None, [], {}):
            return val
    return None


def _is_crowdfunding_model(design: dict[str, Any]) -> bool:
    if design.get("threeMfSkipReason") == "crowdfunding":
        return True
    paid = design.get("paidSetting")
    if isinstance(paid, dict) and str(paid.get("crowdfunding") or "").strip().lower() in {"1", "true"}:
        return True
    project = design.get("crowdfundingInfo")
    return isinstance(project, dict) and _safe_int(project.get("projectId")) > 0


def three_mf_skip_reason(design: dict[str, Any]) -> str | None:
    """Return ``'crowdfunding'``, ``'license'``, or ``None`` when 3MF downloads are allowed."""
    if not isinstance(design, dict):
        return None
    if _is_crowdfunding_model(design):
        return "crowdfunding"
    if design.get("threeMfDownloadAllowed") is False:
        return "license"
    if str(design.get("downloadState") or "").strip().lower() == "not_downloadable":
        return "license"

    license_info = design.get("licenseDescriptionInfo")
    license_desc = license_info if isinstance(license_info, str) else ""
    if isinstance(license_info, dict):
        license_desc = " ".join(
            str(license_info.get(k) or "") for k in ("title", "content", "description")
        )
    license_text = " ".join(
        (
            str(design.get("license") or ""),
            str(design.get("licenseName") or ""),
            license_desc,
        )
    ).lower()
    if "sdfl-ppo" in license_text or "platform print only" in license_text:
        return "license"
    return None


def _extract_source_model_id(design: dict[str, Any], url: str) -> str:
    for key in ("id", "designId", "designID", "modelId", "modelID", "model_id"):
        val = design.get(key)
        if val not in (None, "", 0, "0") and not isinstance(val, bool):
            text = str(val).strip()
            if text:
                return text
    return extract_model_id(url)


def _extract_author(design: dict[str, Any], site_profile: SiteProfile) -> dict[str, str]:
    creator = (
        design.get("designCreator")
        or design.get("author")
        or design.get("user")
        or design.get("creator")
        or {}
    )
    if not isinstance(creator, dict):
        creator = {}
    name = str(
        creator.get("name")
        or creator.get("nickName")
        or creator.get("nickname")
        or design.get("creatorName")
        or ""
    ).strip()
    uid = str(creator.get("uid") or creator.get("id") or creator.get("userId") or "").strip()
    handle = str(creator.get("handle") or creator.get("username") or creator.get("userName") or "").strip()
    raw_url = str(creator.get("homepage") or creator.get("url") or "").strip()
    if not raw_url and handle:
        raw_url = f"{site_profile.web_origin}/zh/@{handle}"
    avatar_url = str(
        creator.get("avatarUrl") or creator.get("avatar") or creator.get("headImg") or ""
    ).strip()
    return {
        "name": name,
        "url": raw_url,
        "avatar_url": avatar_url,
        "uid": uid,
    }


def _normalize_design_pictures(design: dict[str, Any]) -> list[Any]:
    ext = design.get("designExtension")
    if isinstance(ext, dict):
        pics = ext.get("design_pictures")
        if isinstance(pics, list) and pics:
            return pics
    for key in ("designPictures", "design_pictures", "designImages", "images", "pictures"):
        cand = design.get(key)
        if isinstance(cand, list) and cand:
            return cand
    return []


def _extract_images(design: dict[str, Any]) -> list[dict[str, Any]]:
    images: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    cover_url = str(
        design.get("coverUrl")
        or design.get("coverImage")
        or design.get("thumbnail")
        or design.get("thumbnailUrl")
        or ""
    ).strip()
    if cover_url:
        seen_urls.add(cover_url)
        images.append({"kind": "cover", "source_url": cover_url, "position": 0})

    position = 1
    for item in _normalize_design_pictures(design):
        if isinstance(item, str):
            pic_url = item.strip()
        elif isinstance(item, dict):
            pic_url = str(
                item.get("url")
                or item.get("imageUrl")
                or item.get("src")
                or item.get("originalUrl")
                or ""
            ).strip()
        else:
            continue
        if not pic_url or pic_url in seen_urls:
            continue
        seen_urls.add(pic_url)
        images.append({"kind": "design", "source_url": pic_url, "position": position})
        position += 1

    return images


def _extract_attachments(design: dict[str, Any]) -> list[dict[str, Any]]:
    ext = design.get("designExtension")
    if not isinstance(ext, dict):
        return []
    attachments: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for key, category in _ATTACHMENT_CATEGORY_MAP.items():
        items = ext.get(key)
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items, start=1):
            raw_name = ""
            url = ""
            if isinstance(item, dict):
                raw_name = str(
                    item.get("name")
                    or item.get("fileName")
                    or item.get("filename")
                    or item.get("title")
                    or ""
                ).strip()
                url = str(
                    item.get("url")
                    or item.get("downloadUrl")
                    or item.get("download_url")
                    or item.get("src")
                    or ""
                ).strip()
            elif isinstance(item, str):
                url = item.strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            url_name = Path(urlparse(url).path or "").name
            name = Path(raw_name).name if raw_name else (url_name or f"{category}_{idx}")
            attachments.append({"category": category, "name": name, "url": url})
    return attachments


def _extract_raw_instances(design: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("instances", "instanceList", "modelInstances", "profiles", "printProfiles", "printingProfiles"):
        cand = design.get(key)
        if isinstance(cand, list) and cand:
            return [item for item in cand if isinstance(item, dict)]
    return []


def _normalize_filament(item: Any) -> dict[str, Any] | None:
    if isinstance(item, str):
        material = item.strip()
        return {"material": material, "color": "", "weight": 0} if material else None
    if not isinstance(item, dict):
        return None
    material = str(_first_by_keys(item, _FILAMENT_MATERIAL_KEYS) or "").strip()
    color = str(_first_by_keys(item, _FILAMENT_COLOR_KEYS) or "").strip()
    weight = _round_number(_first_by_keys(item, _FILAMENT_WEIGHT_KEYS), digits=1) or 0
    if not material and not color and not weight:
        return None
    return {"material": material or "耗材", "color": color, "weight": weight}


def _extract_instance_meta(inst: dict[str, Any]) -> dict[str, Any]:
    plates = inst.get("plates") if isinstance(inst.get("plates"), list) else []
    plate_count = (
        _safe_int(inst.get("plateCount") or inst.get("plateNum"))
        or len(plates)
    )
    print_time = _round_number(_first_by_keys(inst, _PRINT_TIME_KEYS), digits=0)
    if print_time is None and isinstance(inst.get("prediction"), dict):
        print_time = _round_number(_first_by_keys(inst["prediction"], _PRINT_TIME_KEYS), digits=0)
    print_time_s = int(print_time or 0)

    filaments: list[dict[str, Any]] = []
    for key in ("instanceFilaments", "filaments", "filamentList", "materials"):
        raw_list = inst.get(key)
        if isinstance(raw_list, list):
            for entry in raw_list:
                norm = _normalize_filament(entry)
                if norm is not None:
                    filaments.append(norm)
            if filaments:
                break

    printer_val = (
        inst.get("printer")
        or inst.get("printerName")
        or inst.get("machine")
        or inst.get("deviceName")
        or ""
    )
    if isinstance(printer_val, dict):
        printer = str(printer_val.get("name") or printer_val.get("model") or "").strip()
    else:
        printer = str(printer_val).strip()

    return {
        "plate_count": plate_count,
        "print_time_s": print_time_s,
        "filaments": filaments,
        "printer": printer,
    }


def parse_design(
    design: dict[str, Any],
    *,
    site: SiteKey,
    url: str,
    comments: list[dict[str, Any]],
) -> SourceModel:
    """Parse a raw MakerWorld design dict into a normalized ``SourceModel``."""
    site_profile = get_site(site)
    source_model_id = _extract_source_model_id(design, url)
    canonical_url = canonical_model_url(site_profile, source_model_id) if source_model_id else url

    title = str(
        design.get("title")
        or design.get("name")
        or design.get("modelName")
        or design.get("designName")
        or ""
    ).strip()
    description_html = str(
        design.get("summaryHtml")
        or design.get("summary")
        or design.get("description")
        or ""
    )

    raw_tags = design.get("tags") or design.get("tagsOriginal") or []
    tags: list[str] = []
    if isinstance(raw_tags, list):
        for tag in raw_tags:
            if isinstance(tag, dict):
                text = str(tag.get("name") or tag.get("label") or "").strip()
            else:
                text = str(tag).strip()
            if text:
                tags.append(text)

    counts = design.get("counts") if isinstance(design.get("counts"), dict) else {}
    stats = {
        "likes": _safe_int(design.get("likeCount") or counts.get("likes")),
        "favorites": _safe_int(
            design.get("collectionCount")
            or design.get("favoriteCount")
            or design.get("favCount")
            or counts.get("favorites")
        ),
        "downloads": _safe_int(design.get("downloadCount") or counts.get("downloads")),
        "prints": _safe_int(design.get("printCount") or counts.get("prints")),
        "views": _safe_int(design.get("readCount") or counts.get("views")),
        "comments": _safe_int(
            design.get("commentCount")
            or design.get("commentsCount")
            or design.get("reviewCount")
            or counts.get("comments")
        )
        or len(comments),
    }

    published_at = parse_utc_datetime(
        design.get("createTime")
        or design.get("createdAt")
        or design.get("publishTime")
        or design.get("publishedAt")
    )

    skip_reason = three_mf_skip_reason(design)
    instances: list[dict[str, Any]] = []
    for inst in _extract_raw_instances(design):
        inst_id = str(
            inst.get("id") or inst.get("profileId") or inst.get("instanceId") or ""
        ).strip()
        inst_title = str(
            inst.get("title") or inst.get("name") or inst.get("profileName") or ""
        ).strip()
        inst_state = str(inst.get("downloadState") or "").strip().lower()
        instances.append(
            {
                "instance_id": inst_id,
                "title": inst_title,
                "downloadable": skip_reason is None and inst_state != "not_downloadable",
                "meta": _extract_instance_meta(inst),
            }
        )

    return SourceModel(
        site=site,
        source_model_id=source_model_id,
        url=canonical_url,
        title=title,
        author=_extract_author(design, site_profile),
        description_html=description_html,
        tags=tags,
        stats=stats,
        published_at=published_at,
        images=_extract_images(design),
        instances=instances,
        attachments=_extract_attachments(design),
        comments=list(comments),
        raw=dict(design),
    )
