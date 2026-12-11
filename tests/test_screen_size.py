"""Screen size comes from the dump, not from a value read once at startup.

`wm size` reports the panel in its native orientation, so a size captured at
launch is wrong the moment the phone rotates -- and every click-to-tap mapping
derived from it then lands in the wrong place.
"""
from ghosttap.hierarchy import flatten, parse, screen_size
from ghosttap.panel_model import build_buttons


def _dump(*bounds: str) -> str:
    nodes = "".join(
        f'<node text="b{i}" class="android.widget.Button" clickable="true" '
        f'enabled="true" bounds="{b}" />'
        for i, b in enumerate(bounds)
    )
    return (
        "<?xml version='1.0'?><hierarchy rotation='0'>"
        f'<node class="android.widget.FrameLayout" bounds="[0,0][1080,2160]">{nodes}</node>'
        "</hierarchy>"
    )


def test_screen_size_reads_the_root_window():
    nodes = flatten(parse(_dump("[100,200][300,400]")))
    assert screen_size(nodes) == (1080, 2160)


def test_screen_size_is_unknown_for_an_empty_tree():
    assert screen_size([]) == (0, 0)


def test_screen_size_follows_rotation():
    portrait = "<?xml version='1.0'?><hierarchy rotation='0'><node bounds='[0,0][1080,2160]' /></hierarchy>"
    landscape = "<?xml version='1.0'?><hierarchy rotation='1'><node bounds='[0,0][2160,1080]' /></hierarchy>"
    assert screen_size(flatten(parse(portrait))) == (1080, 2160)
    assert screen_size(flatten(parse(landscape))) == (2160, 1080)


def test_screen_size_takes_the_widest_bounds_in_the_tree():
    """Several windows can be present; the display is the largest extent."""
    xml = (
        "<?xml version='1.0'?><hierarchy rotation='0'>"
        "<node bounds='[0,0][1080,180]' />"
        "<node bounds='[0,180][1080,2160]' />"
        "</hierarchy>"
    )
    assert screen_size(flatten(parse(xml))) == (1080, 2160)


def test_rotation_changes_where_a_click_maps_to():
    """Regression: the same canvas click must map to a different device point
    once the screen has rotated. A stale size silently mis-aims every tap."""
    canvas = (450, 900)
    node = "[0,0][540,1080]"  # top-left quadrant in portrait

    portrait = flatten(parse(_dump(node)))
    landscape_xml = _dump(node).replace("[0,0][1080,2160]", "[0,0][2160,1080]")
    landscape = flatten(parse(landscape_xml))

    p_btn = build_buttons(portrait, screen_size(portrait), canvas)[0]
    l_btn = build_buttons(landscape, screen_size(landscape), canvas)[0]

    # Same device element, same canvas: a wider screen scales down more.
    assert p_btn.tap == l_btn.tap == (270, 540)
    assert p_btn.rect != l_btn.rect
    assert l_btn.rect[2] < p_btn.rect[2]
