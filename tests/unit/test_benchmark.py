from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from benchmarks.bench_vs_anvil import measure


def sample(result):
    web3 = Mock()
    web3.eth.accounts = ["sender", "recipient"]
    web3.eth.get_balance.side_effect = [10, 110]
    replies = {
        "evm_snapshot": "0x1",
        "evm_revert": True,
        "eth_sendTransaction": "0x1234",
        "eth_getTransactionReceipt": {"status": "0x1", "contractAddress": "0xabcd"},
        "eth_call": result,
    }
    web3.provider.make_request.side_effect = lambda method, params: {"result": replies[method]}
    return measure(lambda: nullcontext(web3))


def test_benchmark_accepts_abi_word():
    assert len(sample("0x" + "00" * 31 + "2A")) == 4


@pytest.mark.parametrize("result", ["0x2a", "0x" + "00" * 32 + "2a", "0x" + "00" * 31 + "2b", None])
def test_benchmark_rejects_malformed_or_wrong_return(result):
    with pytest.raises(RuntimeError, match="Unexpected return value"):
        sample(result)
