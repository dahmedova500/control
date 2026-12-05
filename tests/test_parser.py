from app.parser import parse_groups_and_time


def test_parse_mixed_groups_two_times():
    rows = parse_groups_and_time("гр. 1, 4: 08:30; гр. 2, 3, 5: 14:00")
    assert len(rows) == 5
    by_g = dict(rows)
    assert by_g["1"] == "08:30"
    assert by_g["4"] == "08:30"
    assert by_g["2"] == "14:00"
    assert by_g["3"] == "14:00"
    assert by_g["5"] == "14:00"


def test_parse_range():
    rows = parse_groups_and_time("гр. 1–3: 09:00")
    assert [g for g, _ in rows] == ["1", "2", "3"]
    assert all(t == "09:00" for _, t in rows)


def test_parse_named_group():
    rows = parse_groups_and_time("гр. 1_ПД: 09:00")
    assert rows == [("1_ПД", "09:00")]
