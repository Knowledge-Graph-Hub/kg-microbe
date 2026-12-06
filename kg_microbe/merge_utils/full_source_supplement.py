"""Admit separately reviewed source identities into the complete ordinary and registry graph."""

from kg_microbe.merge_utils.registry_default import DefaultRegistryOverlay
from kg_microbe.merge_utils.reviewed_mim_source_supplement import NativeSourceReview
from kg_microbe.merge_utils.singleton_source_review import SINGLETONS
from kg_microbe.transform_utils.mim_registry.registry import require
from kg_microbe.utils.ingredient_bundle_contract import read_json


def selected_source_reviews(selection):
    """Select a separate native admission policy for each accepted scientific scope."""
    policies = {"mediadive-1977-2024": None, **SINGLETONS}
    require(
        isinstance(selection, dict)
        and set(selection) == {"profile", "packages"}
        and selection["profile"] == "kg-microbe-reviewed-source-supplements/v1"
        and isinstance(selection["packages"], dict)
        and "mediadive-1977-2024" in selection["packages"]
        and selection["packages"].keys() <= policies.keys(),
        "Select the separately admitted native source reviews for the full graph",
    )
    return {scope: policies[scope] for scope in selection["packages"]}


class FullSourceSupplement(DefaultRegistryOverlay):
    """Index every original graph row and only the additional edges admitted from the selected review packages."""

    archive_name = "merged-kg-reviewed-source-supplement"
    output_name = "merged-reviewed-source-supplement"
    template_name = "merge.reviewed-source-supplement.yaml"
    template_sha256 = "84699640060d9206a119a847879343ec5bf1c28fe51e0469896243a436b3de01"

    def __init__(self, config, admission, paths, output):
        """Require the complete normal selection and bind each named review through its separate acceptance contract."""
        super().__init__(config, admission, paths, output)
        root = output.parent.parent
        selector = root.parent / "reviewed-mim-source-supplements/selection.json"
        selection = read_json(admission.capture(selector, retain=True))
        self.reviews, claims, locators = {}, {}, set()
        for scope, singleton in selected_source_reviews(selection).items():
            review = NativeSourceReview(
                selection["packages"][scope],
                admission,
                root / "data/transformed/mediadive",
                output,
                admission.mim_registry_build[1],
                singleton=singleton,
            )
            self.reviews[scope] = review
            coordinates = review.receipt["source_coordinates"]
            require(not locators.intersection(coordinates), "Native source reviews overlap at a provider observation")
            locators.update(coordinates)
            for claim in review.claims:
                require(claim["subject"] not in claims, "Scientific source scopes overlap")
                claims[claim["subject"]] = claim
        self.source_claims = tuple(claims.values())
        self.receipt["source_supplements"] = {
            "selector_sha256": admission.capture(selector)["sha256"],
            "packages": {scope: review.receipt for scope, review in self.reviews.items()},
            "additional_edges": len(claims),
            "original_provider_occurrences": len(locators),
        }

    def verify_archive(self, directory):
        """Revalidate every independent scientific package and the complete archived graph."""
        for review in self.reviews.values():
            review.verify_current()
        super().verify_archive(directory)
