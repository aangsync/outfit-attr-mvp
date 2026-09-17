from app.schema import ClothingItem, OutfitAnalysis


def test_outfit_analysis_accepts_a_complete_item():
    item = ClothingItem(
        category="top",
        subcategory="wrap blouse",
        color_primary="ivory",
        color_secondary=["gold"],
        pattern="solid",
        material_guess="silk",
        silhouette="wrap",
        fit="relaxed",
        sleeve="long",
        neckline="v-neck",
        visible_details=["tie waist"],
        style_tags=["quiet luxury"],
        search_query="ivory silk wrap blouse long sleeve",
        confidence=0.86,
    )
    analysis = OutfitAnalysis(
        outfit_vibe="understated evening look",
        palette=["ivory", "gold"],
        occasion_guess=["dinner"],
        items=[item],
    )
    assert "item_count" not in analysis.model_dump()
    assert analysis.items[0].category == "top"


def test_confidence_must_be_between_zero_and_one():
    try:
        ClothingItem(
            category="shoes",
            subcategory="boot",
            color_primary="black",
            pattern="solid",
            search_query="black boots",
            confidence=1.4,
        )
    except Exception as exc:
        assert "confidence" in str(exc).lower()
    else:
        raise AssertionError("expected validation error for confidence")


def test_item_bounding_box_must_stay_inside_image():
    item = ClothingItem(
        category="bag",
        subcategory="shoulder bag",
        color_primary="black",
        pattern="solid",
        search_query="black leather shoulder bag",
        bounding_box={"x": 0.6, "y": 0.2, "width": 0.3, "height": 0.5},
        confidence=0.9,
    )

    assert item.bounding_box is not None
    assert item.bounding_box.x == 0.6
