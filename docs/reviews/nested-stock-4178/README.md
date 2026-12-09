# MediaDive stock 4178

The v7 ingredient manifest extends v6 with the 21 reviewed references to MediaDive solution 4178. The source writer retains each original provider observation and adds a whole-stock ingredient edge to permanent owner MIM:0002523. Four other solution IDs share its preferred name. The manifest selects these references by the original numeric ID, complete source-row digest and location. [MIM intake](https://github.com/CultureBotAI/MediaIngredientMech/pull/1984)

The owner has two earlier mapping decisions. The KG reader reopens the original supported and withheld SSSOM files and compares both complete rows to the physical disposition ledger. Row 2826 retains its withheld close match to NCIT:C896. Row 2827 retains its supported exact match to the KG-local ingredient. The derived ingredient endpoint is MIM.ingredient:0002523.

The one-position check reopened the v6 finalized source, original provider input, both scientific reviews' packet and two mapping decisions. It verified the original and derived role at the same coordinate. The canary records zero published graph positions. [Canary](canary.json)

To reproduce the source check, place the complete 4178 intake beside the v6 input files and packaged v7 manifest. Run `kg transform -s mediadive --reviewed-ingredient-manifest PATH` and `kg check-ingredient-release SELECTION` with the selected v7 digest and paired native registry. The stock staging and archive helpers accept `--stock 4178`. [Prepare and verify the roster](../../../scripts/adhoc/rehearse_nested_material_2074.py) · [Stage private inputs](../../../scripts/adhoc/stage_nested_stock_successor.py) · [Verify the finalized graph delta and source archive](../../../scripts/adhoc/archive_nested_material_source_2074.py)
