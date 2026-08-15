# Repair one malformed assessment response

Repair the supplied response only. Return one JSON object matching the original packet response schema, with the original packet identifier and a findings array.

Do not add source material, evidence IDs, candidates, or conclusions. Use only the original packet and the reported validation errors. Preserve every valid finding and retain low-confidence, high-impact findings for investigation. Return no prose outside the JSON object.
