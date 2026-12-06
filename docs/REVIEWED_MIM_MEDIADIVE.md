# Private December registry and MediaDive graph

The explicit paired configuration admits the complete source-independent MIM registry and the ordinary MediaDive transform built with the December supported and unified SSSOM. Both sources require normal source finalization, full recursive producer freshness and the same physical KGM checkout. The MediaDive input records must identify supported SHA-256 `e170af70…` and corrected unified SHA-256 `2f538fa6…`.

Copy `config/merge.mim-registry-mediadive.yaml` to the private registry workspace. Set the two MediaDive paths to the nodes and edges of its original finalized output. Run `poetry run kg merge -y "$RUN/merge.mim-registry-mediadive.yaml"`. Its private destination is `$RUN/merged-registry-mediadive/mim-registry-mediadive.tar.gz`.

For a shared external database identifier, the paired graph keeps the ordinary MediaDive declaration exactly, including its provider label and existing aliases. The standalone registry source and complete SSSOM assertions retain their source-specific external evidence. The paired graph preserves every source assertion, including original recipe identifiers and scalar observations. Its archived verification rejects added, dropped, redirected or pooled assertions.

The ordinary MediaDive solution edges reference the ChEBI mixture parent `CHEBI:60004`. When that node is absent from both selected source tables, the paired graph reads that single original declaration from the already admitted whole ontology dependency. Its source row and member digest are recorded in the private archive. Other missing endpoints fail the build. No new mappings are inferred from the shared database identifiers, labels, aliases or upstream closure.
