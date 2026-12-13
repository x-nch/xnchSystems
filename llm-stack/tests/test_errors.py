from xnch_llm.errors import ErrorCode, VramInsufficient, XnchLlmError


def test_error_carries_code_and_message():
    err = VramInsufficient("need 9000 MB, free 4000 MB")
    assert isinstance(err, XnchLlmError)
    assert err.code == ErrorCode.VRAM_INSUFFICIENT
    assert "9000" in str(err)
