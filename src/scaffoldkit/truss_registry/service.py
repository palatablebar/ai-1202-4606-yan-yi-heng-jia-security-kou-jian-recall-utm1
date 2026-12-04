import json
import sqlite3
from typing import Any, Dict, List, Sequence

from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem, TrussKitEditionRecord, TrussKitStageSummary
from scaffoldkit.truss_registry.stock_ledger import (
    scf_deserialize_catalog,
    scf_serialize_catalog,
    scf_validate_stage_rows,
)


class TrussKitCatalogConflictError(RuntimeError):
    pass


class TrussKitCatalogService:
    def __init__(self, scf_conn: sqlite3.Connection) -> None:
        self._scf_conn = scf_conn

    def current_scf_cat_gen(self) -> int:
        scf_row = self._scf_conn.execute(
            "SELECT scf_generation FROM scf_edition_ledger WHERE scf_domain_slot = ?",
            ("catalog",),
        ).fetchone()
        return int(scf_row[0]) if scf_row else 1

    def list_scf_items(self) -> List[TrussKitCatalogItem]:
        scf_rows = self._scf_conn.execute(
            "SELECT kit_id, rigkit_title, truss_profile, rigkit_code, rigkit_tags_json, safe_load_kn, "
            "scf_base_score, rigkit_exp_pos, rigkit_is_new, scf_win_start, scf_win_end, rigkit_meta_json "
            "FROM scf_active_rigkits ORDER BY kit_id ASC"
        ).fetchall()
        return [
            TrussKitCatalogItem(
                kit_id=r[0],
                rigkit_title=r[1],
                truss_profile=r[2],
                rigkit_code=r[3],
                scf_tags=tuple(json.loads(r[4])),
                safe_load_kn=float(r[5]),
                scf_base_score=float(r[6]),
                rigkit_exp_pos=int(r[7]),
                rigkit_is_new=bool(r[8]),
                scf_win_start=r[9],
                scf_win_end=r[10],
                scf_meta=json.loads(r[11]),
            )
            for r in scf_rows
        ]

    def stage_scf_batch(self, scf_batch_id: str, scf_rows: Sequence[Dict[str, Any]], scf_at: str) -> TrussKitStageSummary:
        scf_bid = scf_batch_id.strip()
        if not scf_bid:
            raise ValueError("SCF_EMPTY_BATCH_ID")
        scf_ok, scf_bad = scf_validate_stage_rows(scf_rows)
        with self._scf_conn:
            self._scf_conn.execute("DELETE FROM scf_staged_rigkits WHERE scf_batch_id = ?", (scf_bid,))
            for rig_pack in scf_ok:
                self._scf_conn.execute(
                    "INSERT INTO scf_staged_rigkits (scf_batch_id, kit_id, scf_snapshot_json, scf_updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (scf_bid, rig_pack.kit_id, json.dumps(rig_pack.serialize_scf_item(), ensure_ascii=False), scf_at),
                )
        return TrussKitStageSummary(scf_batch_id=scf_bid, scf_accepted_n=len(scf_ok), scf_rejected_rows=tuple(scf_bad))

    def _save_scf_snapshot(self, scf_gen: int, scf_act: str, scf_at: str) -> TrussKitEditionRecord:
        scf_cur = self.list_scf_items()
        scf_blob = scf_serialize_catalog(scf_cur)
        self._scf_conn.execute(
            "INSERT OR REPLACE INTO scf_catalog_snapshots (scf_generation, scf_source_action, scf_updated_at, scf_snapshot_json) "
            "VALUES (?, ?, ?, ?)",
            (scf_gen, scf_act, scf_at, scf_blob),
        )
        return TrussKitEditionRecord(scf_generation=scf_gen, scf_item_n=len(scf_cur), scf_source_action=scf_act, scf_pub_at=scf_at)

    def _upsert_scf_row(self, rig_pack: TrussKitCatalogItem) -> None:
        self._scf_conn.execute(
            "INSERT INTO scf_active_rigkits "
            "(kit_id, rigkit_title, truss_profile, rigkit_code, rigkit_tags_json, safe_load_kn, "
            "scf_base_score, rigkit_exp_pos, rigkit_is_new, scf_win_start, scf_win_end, rigkit_meta_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(kit_id) DO UPDATE SET "
            "rigkit_title=excluded.rigkit_title, truss_profile=excluded.truss_profile, rigkit_code=excluded.rigkit_code, "
            "rigkit_tags_json=excluded.rigkit_tags_json, safe_load_kn=excluded.safe_load_kn, "
            "scf_base_score=excluded.scf_base_score, rigkit_exp_pos=excluded.rigkit_exp_pos, "
            "rigkit_is_new=excluded.rigkit_is_new, scf_win_start=excluded.scf_win_start, "
            "scf_win_end=excluded.scf_win_end, rigkit_meta_json=excluded.rigkit_meta_json",
            (
                rig_pack.kit_id,
                rig_pack.rigkit_title,
                rig_pack.truss_profile,
                rig_pack.rigkit_code,
                json.dumps(list(rig_pack.scf_tags), ensure_ascii=False),
                rig_pack.safe_load_kn,
                rig_pack.scf_base_score,
                rig_pack.rigkit_exp_pos,
                1 if rig_pack.rigkit_is_new else 0,
                rig_pack.scf_win_start,
                rig_pack.scf_win_end,
                json.dumps(rig_pack.scf_meta, ensure_ascii=False),
            ),
        )

    def publish_scf_batch(self, scf_batch_id: str, scf_exp_gen: int, scf_at: str) -> TrussKitEditionRecord:
        scf_live = self.current_scf_cat_gen()
        if int(scf_exp_gen) != scf_live:
            raise TrussKitCatalogConflictError(f"SCF_STALE_GENERATION: expected={scf_exp_gen} live={scf_live}")
        scf_staged = self._scf_conn.execute(
            "SELECT scf_snapshot_json FROM scf_staged_rigkits WHERE scf_batch_id = ? ORDER BY kit_id ASC",
            (scf_batch_id,),
        ).fetchall()
        if not scf_staged:
            raise ValueError(f"SCF_EMPTY_STAGE_BATCH: {scf_batch_id}")
        with self._scf_conn:
            scf_has = self._scf_conn.execute("SELECT 1 FROM scf_catalog_snapshots WHERE scf_generation = ?", (scf_live,)).fetchone()
            if scf_has is None:
                self._save_scf_snapshot(scf_live, "baseline", scf_at)
            for (scf_pstr,) in scf_staged:
                rig_pack = scf_deserialize_catalog("[" + scf_pstr + "]")[0]
                self._upsert_scf_row(rig_pack)
            self._scf_conn.execute("DELETE FROM scf_staged_rigkits WHERE scf_batch_id = ?", (scf_batch_id,))
            scf_next = scf_live + 1
            self._scf_conn.execute(
                "UPDATE scf_edition_ledger SET scf_generation = ?, scf_updated_at = ? WHERE scf_domain_slot = ?",
                (scf_next, scf_at, "catalog"),
            )
            return self._save_scf_snapshot(scf_next, f"publish:{scf_batch_id}", scf_at)

    def restore_scf_generation(self, scf_target_gen: int, scf_exp_gen: int, scf_at: str) -> TrussKitEditionRecord:
        scf_live = self.current_scf_cat_gen()
        if int(scf_exp_gen) != scf_live:
            raise TrussKitCatalogConflictError(f"SCF_STALE_GENERATION: expected={scf_exp_gen} live={scf_live}")
        scf_snap = self._scf_conn.execute(
            "SELECT scf_snapshot_json FROM scf_catalog_snapshots WHERE scf_generation = ?",
            (int(scf_target_gen),),
        ).fetchone()
        if scf_snap is None:
            raise ValueError(f"SCF_UNKNOWN_SNAPSHOT: {scf_target_gen}")
        rig_packs = scf_deserialize_catalog(scf_snap[0])
        with self._scf_conn:
            self._scf_conn.execute("DELETE FROM scf_active_rigkits")
            for rig_pack in rig_packs:
                self._upsert_scf_row(rig_pack)
            scf_next = scf_live + 1
            self._scf_conn.execute(
                "UPDATE scf_edition_ledger SET scf_generation = ?, scf_updated_at = ? WHERE scf_domain_slot = ?",
                (scf_next, scf_at, "catalog"),
            )
            return self._save_scf_snapshot(scf_next, f"restore:{scf_target_gen}", scf_at)
