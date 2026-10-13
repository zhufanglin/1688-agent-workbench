from app.services.detail_text_policy import MARKER, apply_detail_text_policy


def test_long_detail_contract_preserves_copy_and_does_not_duplicate():
    original = '电商详情长图，文字：工作间隙、朋友小聚、净含量900ml'
    enriched = apply_detail_text_policy(original, '1440x3120')
    assert enriched.startswith(original)
    assert MARKER in enriched
    assert apply_detail_text_policy(enriched, '1440x3120') == enriched


def test_unrelated_images_are_unaffected():
    for prompt, size in [('电商主图', '1024x1024'), ('山水画', '1440x3120'), ('详情', 'auto')]:
        assert apply_detail_text_policy(prompt, size) == prompt
