from typing import Sequence

from scaffoldkit.rigging_parser.contracts import TrussKitParsedQuery
from scaffoldkit.truss_registry.contracts import TrussKitCatalogItem
from scaffoldkit.load_interlock.contracts import TrussKitVisibilitySnapshot
from scaffoldkit.kit_candidates.contracts import TrussKitRecallResult
from scaffoldkit.kit_candidates.cooccur_recall import scf_execute_recall


class TrussKitRecallService:
    def retrieve_scf_candidates(
        self,
        scf_parsed: TrussKitParsedQuery,
        rig_packs: Sequence[TrussKitCatalogItem],
        scf_vis: TrussKitVisibilitySnapshot,
        scf_tzone: str = "",
        scf_bscale: float = 1.0,
        scf_sscale: float = 1.0,
    ) -> TrussKitRecallResult:
        scf_vset = set(scf_vis.scf_visible_ids)
        scf_vitems = [it for it in rig_packs if it.kit_id in scf_vset]
        return scf_execute_recall(
            scf_vis_items=scf_vitems,
            scf_qterms=scf_parsed.scf_terms,
            scf_tzone=scf_tzone,
            scf_all_masked=scf_vis.scf_all_masked,
            scf_mreason=scf_vis.scf_mask_reason,
            scf_bscale=scf_bscale,
            scf_sscale=scf_sscale,
        )
