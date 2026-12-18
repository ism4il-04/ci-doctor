from shop.report import render


def test_render_has_headers():
    assert "product" in render([("mug", 3)])
