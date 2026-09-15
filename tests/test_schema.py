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
        item_count=1,
        outfit_vibe="understated evening look",
        palette=["ivory", "gold"],
        occasion_guess=["dinner"],
        items=[item],
    )
    assert analysis.item_count == 1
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


def test_item_count_is_derived_from_items():
    analysis = OutfitAnalysis(
        item_count=7,
        outfit_vibe="",
        palette=[],
        items=[],
    )

    assert analysis.item_count == 0
