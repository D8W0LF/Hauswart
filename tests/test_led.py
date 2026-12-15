from hauswart.led import render

R, G, B, A, M = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 0, 0), (255, 0, 255)


def test_off_when_nothing_due():
    assert render(5, 0, []) == [(0, 0, 0)] * 5


def test_segments_split_evenly():
    assert render(6, 0, [G, B]) == [G, G, G, B, B, B]
    assert render(5, 0, [R, G, B]) == [R, R, G, G, B]


def test_cycle_layout():
    assert render(3, 0, [G, B], layout="cycle") == [G] * 3
    assert render(3, 2.5, [G, B], layout="cycle") == [B] * 3


def test_alert_without_waste_is_solid_red():
    for t in (0, 0.5, 1.5, 7.2, 3600):
        assert render(4, t, [], alert=A) == [A] * 4


def test_alert_alternates_with_waste_every_second():
    assert render(4, 0.5, [G], alert=A) == [A] * 4
    assert render(4, 1.5, [G], alert=A) == [G] * 4
    assert render(4, 2.5, [G], alert=A) == [A] * 4


def test_alert_cycles_through_multiple_bins():
    seq = [render(2, t + 0.5, [G, B], alert=A)[0] for t in range(6)]
    assert seq == [A, G, B, A, G, B]


def test_alert_pixel_mode_and_status_pixel():
    assert render(4, 0, [G], alert=A, alert_mode="pixel") == [G, G, G, A]
    assert render(3, 0, [], status_pixel=M) == [(0, 0, 0), (0, 0, 0), M]
