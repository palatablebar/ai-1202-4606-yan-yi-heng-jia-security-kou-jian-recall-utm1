import json
from typing import Any, Dict, List, Sequence, Tuple

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem, TrussKitRejectedRow

_SCF_EMPTY_SENTINELS = {"", "-", "n/a", "null", "none", "未知"}


def scf_validate_stage_rows(
    scf_raw_batch: Sequence[Dict[str, Any]],
) -> Tuple[List[TrussKitCatalogItem], List[TrussKitRejectedRow]]:
    scf_ok: List[TrussKitCatalogItem] = []
    scf_bad: List[TrussKitRejectedRow] = []
    scf_seen_keys = set()

    for scf_idx, scf_rec in enumerate(scf_raw_batch):
        if not isinstance(scf_rec, dict):
            scf_bad.append(TrussKitRejectedRow(scf_idx, "", "SCF_MALFORMED_ROW", "rigkit row must be dict"))
            continue
        scf_iid = str(scf_rec.get("kit_id", scf_rec.get("item_id", ""))).strip()
        scf_ttl = str(scf_rec.get("title", scf_rec.get("rigkit_title", ""))).strip()
        scf_zn = str(scf_rec.get("truss_profile", scf_rec.get("zone", ""))).strip()
        scf_cd = str(scf_rec.get("spec_code", scf_rec.get("code", ""))).strip()

        if scf_iid.lower() in _SCF_EMPTY_SENTINELS:
            scf_bad.append(TrussKitRejectedRow(scf_idx, scf_iid, "SCF_MISSING_ID", "missing kit_id"))
            continue
        if scf_iid in scf_seen_keys:
            scf_bad.append(TrussKitRejectedRow(scf_idx, scf_iid, "SCF_DUPLICATE_BATCH_ID", "duplicate kit_id"))
            continue
        if scf_ttl.lower() in _SCF_EMPTY_SENTINELS or scf_zn.lower() in _SCF_EMPTY_SENTINELS or scf_cd.lower() in _SCF_EMPTY_SENTINELS:
            scf_bad.append(TrussKitRejectedRow(scf_idx, scf_iid, "SCF_MISSING_REQUIRED_FIELD", "rigkit title/zone/code missing"))
            continue

        scf_rtags = scf_rec.get("tags", [])
        if not isinstance(scf_rtags, list) or not [t for t in scf_rtags if str(t).strip()]:
            scf_bad.append(TrussKitRejectedRow(scf_idx, scf_iid, "SCF_EMPTY_TAGS", "rigkit tags empty"))
            continue
        scf_tags = tuple(str(t).strip() for t in scf_rtags if str(t).strip())

        try:
            scf_mv = float(scf_rec.get("safe_load_kn", scf_rec.get("base_metric", -1.0)))
            scf_sv = float(scf_rec.get("scf_base_score", scf_rec.get("base_score", -1.0)))
            scf_ep = max(1, int(scf_rec.get("exposure_pos", 1)))
        except (TypeError, ValueError):
            scf_bad.append(TrussKitRejectedRow(scf_idx, scf_iid, "SCF_INVALID_NUMERIC", "invalid safe_load_kn or score"))
            continue

        if scf_mv < 0.0:
            scf_bad.append(TrussKitRejectedRow(scf_idx, scf_iid, "SCF_NEGATIVE_METRIC", f"safe_load_kn {scf_mv} < 0"))
            continue
        if not (0.0 <= scf_sv <= 1.0):
            scf_bad.append(TrussKitRejectedRow(scf_idx, scf_iid, "SCF_SCORE_OUT_OF_RANGE", f"scf_base_score {scf_sv} out of range"))
            continue

        scf_ws = str(scf_rec.get("window_start", "2026-01-01T00:00:00Z")).strip()
        scf_we = str(scf_rec.get("window_end", "2027-06-01T00:00:00Z")).strip()
        if scf_we <= scf_ws:
            scf_bad.append(TrussKitRejectedRow(scf_idx, scf_iid, "SCF_INVALID_WINDOW", "scf_win_end <= scf_win_start"))
            continue

        scf_std_keys = {
            "kit_id", "item_id", "title", "rigkit_title", "truss_profile", "zone",
            "spec_code", "code", "tags", "safe_load_kn", "base_metric",
            "scf_base_score", "base_score", "exposure_pos", "is_new",
            "window_start", "window_end", "extra_meta",
        }
        scf_meta = dict(scf_rec.get("extra_meta", {})) if isinstance(scf_rec.get("extra_meta"), dict) else {}
        for scf_mk, scf_mv2 in scf_rec.items():
            if scf_mk not in scf_std_keys:
                scf_meta[scf_mk] = scf_mv2

        scf_seen_keys.add(scf_iid)
        scf_ok.append(
            TrussKitCatalogItem(
                kit_id=scf_iid,
                rigkit_title=scf_ttl,
                truss_profile=scf_zn,
                rigkit_code=scf_cd,
                scf_tags=scf_tags,
                safe_load_kn=scf_mv,
                scf_base_score=scf_sv,
                rigkit_exp_pos=scf_ep,
                rigkit_is_new=bool(scf_rec.get("is_new", False)),
                scf_win_start=scf_ws,
                scf_win_end=scf_we,
                scf_meta=scf_meta,
            )
        )
    return scf_ok, scf_bad


def scf_serialize_catalog(rig_packs: Sequence[TrussKitCatalogItem]) -> str:
    scf_ord = sorted(rig_packs, key=lambda x: x.kit_id)
    return json.dumps([it.serialize_scf_item() for it in scf_ord], ensure_ascii=False, sort_keys=True)


def scf_deserialize_catalog(scf_blob: str) -> List[TrussKitCatalogItem]:
    scf_raw = json.loads(scf_blob)
    scf_out: List[TrussKitCatalogItem] = []
    for scf_e in scf_raw:
        scf_out.append(
            TrussKitCatalogItem(
                kit_id=str(scf_e["kit_id"]),
                rigkit_title=str(scf_e["title"]),
                truss_profile=str(scf_e["truss_profile"]),
                rigkit_code=str(scf_e["spec_code"]),
                scf_tags=tuple(scf_e["tags"]),
                safe_load_kn=float(scf_e["safe_load_kn"]),
                scf_base_score=float(scf_e["scf_base_score"]),
                rigkit_exp_pos=int(scf_e.get("exposure_pos", 1)),
                rigkit_is_new=bool(scf_e.get("is_new", False)),
                scf_win_start=str(scf_e["window_start"]),
                scf_win_end=str(scf_e["window_end"]),
                scf_meta=dict(scf_e.get("extra_meta", {})),
            )
        )
    return scf_out
