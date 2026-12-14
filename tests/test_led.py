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


def test_alert_blinks_over_waste():
    assert render(4, 0.5, [G], alert=A) == [A] * 4
    assert render(4, 1.5, [G], alert=A) == [G] * 4


def test_alert_pixel_mode_and_status_pixel():
    assert render(4, 0, [G], alert=A, alert_mode="pixel") == [G, G, G, A]
    assert render(3, 0, [], status_pixel=M) == [(0, 0, 0), (0, 0, 0), M]
