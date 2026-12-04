"""Order ranking for reverse sample-sheet email order (src/send_order.py)."""
from send_order import (PRIORITY_CEILING, lanes_from_config_ids, order_positions,
                        rule_suffix, send_priorities)

# (lane, group) -> order_id, shaped like the Snakefile's ORDER_ID_LOOKUP.
# 0199I-07 spans L7G2 and L8G1, as on xR904.
LOOKUP = {
    (1, 1): "0199I-06",
    (6, 2): "0199I-03",
    (7, 2): "0199I-07",
    (7, 14): "0199I-05",
    (8, 1): "0199I-07",
}


def ranked(priorities):
    """Order IDs, first-to-start first."""
    return sorted(priorities, key=priorities.get, reverse=True)


def test_reverse_sample_sheet_order():
    pri = send_priorities(["0199I-06", "0199I-03", "0199I-05", "0199I-07"], LOOKUP)
    assert ranked(pri) == ["0199I-07", "0199I-05", "0199I-03", "0199I-06"]


def test_multi_lane_order_ranks_at_its_latest_position():
    assert order_positions(["0199I-07"], LOOKUP) == {"0199I-07": (8, 1)}


def test_unplaced_orders_fall_back_to_lane_then_rank_last():
    pri = send_priorities(["0199I-06", "FLEX-1", "GHOST"], LOOKUP, {"FLEX-1": [3]})
    assert ranked(pri) == ["FLEX-1", "0199I-06", "GHOST"]


def test_priorities_are_distinct_and_below_the_ceiling():
    """DRAGEN (100/90) shares project_link's serial slot; ranks must stay under it."""
    oids = [f"O-{i}" for i in range(200)]
    pri = send_priorities(oids, {(1, i): oid for i, oid in enumerate(oids)})
    assert len(set(pri.values())) == len(oids)
    assert all(0 < p < PRIORITY_CEILING for p in pri.values())


def test_duplicate_order_ids_are_ranked_once():
    assert list(send_priorities(["0199I-06", "0199I-06"], LOOKUP)) == ["0199I-06"]


def test_lanes_from_config_ids():
    assert lanes_from_config_ids(["lane6", "lane8_flexbar", "sweep"]) == [6, 8]


def test_rule_suffix_is_an_identifier():
    suffix = rule_suffix("lane7", "LunE_0199I-07_xR904_L7_G2")
    assert suffix == "lane7_LunE_0199I_07_xR904_L7_G2"
    assert suffix.isidentifier()
