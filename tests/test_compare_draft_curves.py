import pytest

from scripts.compare_draft_curves import compare


def example():
    curve = [dict(at=i*300, pos=80 if i%2 else 20) for i in range(14)]
    return dict(start_ms=0, end_ms=3900, approved=curve,
                before=dict(actions=[dict(at=p['at'], pos=100-p['pos']) for p in curve], coverage=1),
                after=dict(actions=curve, coverage=1))


def test_compare_missing_and_wrong_direction():
    reversed_curve = example()
    missing = example()
    missing['before'] = dict(actions=[])
    missing['after']['coverage'] = .8
    result = compare([reversed_curve, missing])
    assert result['total'] == 2 and result['paired'] == 1
    assert result['after']['curves'] == 2 and result['after']['passed'] == 1
    assert result['before']['curves'] == 1 and result['before']['passed'] == 0
    assert result['before']['paired_mean']['correlation'] == -1
    assert result['before']['paired_mean']['turn_f1'] == 0
    assert result['after']['paired_mean']['turn_f1'] == 1
    assert result['after']['paired_mean']['mae'] == 0


def test_no_pairs_and_invalid_timestamps():
    row = example()
    row['before']['actions'] = []
    assert compare([row])['after']['paired_mean'] is None
    row['approved'][1]['at'] = 0
    with pytest.raises(ValueError):
        compare([row])
