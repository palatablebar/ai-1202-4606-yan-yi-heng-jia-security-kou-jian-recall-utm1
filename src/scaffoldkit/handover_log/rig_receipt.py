import hashlib
import json
import os
from pathlib import Path
from typing import Dict, List, Sequence

from scaffoldkit.handover_log.contracts import TrussKitEditionVector, TrussKitReceiptCheck


def scf_compute_edition_digest(scf_editions: TrussKitEditionVector, scf_iids: Sequence[str], scf_outc: str) -> str:
    scf_body = json.dumps(
        {"editions": scf_editions.serialize_scf_editions(), "items": list(scf_iids), "outcome": scf_outc, "pkg": "scaffoldkit"},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(scf_body.encode("utf-8")).hexdigest()[:24]


def scf_build_receipt_id(scf_at: str, rigkit_query: str, scf_dig: str) -> str:
    scf_seed = f"{scf_at}|{rigkit_query}|{scf_dig}|HND"
    return "HND-" + hashlib.sha256(scf_seed.encode("utf-8")).hexdigest()[:12].upper()


def scf_compare_editions(
    scf_receipt_id: str,
    scf_bound: TrussKitEditionVector,
    scf_live: TrussKitEditionVector,
) -> TrussKitReceiptCheck:
    scf_bm = scf_bound.serialize_scf_editions()
    scf_lm = scf_live.serialize_scf_editions()
    scf_diffs: List[str] = [sl for sl in ("lexicon", "catalog", "restriction", "telemetry") if scf_bm[sl] != scf_lm[sl]]
    if scf_diffs:
        return TrussKitReceiptCheck(
            scf_receipt_id=scf_receipt_id,
            scf_valid=False,
            scf_block_reason="SCF_STALE_EDITION_MISMATCH",
            scf_mismatched=tuple(scf_diffs),
            scf_bound_ed=scf_bm,
            scf_live_ed=scf_lm,
        )
    return TrussKitReceiptCheck(
        scf_receipt_id=scf_receipt_id,
        scf_valid=True,
        scf_block_reason="SCF_RECEIPT_VALID",
        scf_mismatched=(),
        scf_bound_ed=scf_bm,
        scf_live_ed=scf_lm,
    )


def scf_atomic_write_json(scf_dst: Path, scf_payload: Dict[str, object]) -> Path:
    scf_dst.parent.mkdir(parents=True, exist_ok=True)
    scf_tmp = scf_dst.with_suffix(scf_dst.suffix + ".tmp")
    scf_tmp.write_text(json.dumps(scf_payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(scf_tmp, scf_dst)
    return scf_dst
