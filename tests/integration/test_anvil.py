from ape import networks

from benchmarks.bench_vs_anvil import anvil_node, deploy_call, mined_receipt, rpc, transaction


def exercise(web3):
    sender, recipient = web3.eth.accounts[:2]
    initial = web3.eth.get_balance(recipient)
    key = rpc(web3, "evm_snapshot", [])
    rpc(web3, "anvil_setBalance", [recipient, "0x12345"])
    tx_hash = rpc(
        web3, "eth_sendTransaction", [transaction(sender, to=recipient, gas="0x5208", value="0x1")]
    )
    receipt = mined_receipt(web3, tx_hash)
    observed = (
        web3.eth.get_balance(recipient),
        web3.eth.get_transaction_count(sender),
        receipt["status"],
        deploy_call(web3, sender),
    )
    assert rpc(web3, "evm_revert", [key]) is True
    assert web3.eth.get_balance(recipient) == initial and web3.eth.block_number == 0
    return observed


def test_anvil_parity():
    with networks.ethereum.local.use_provider("zevm", disconnect_after=True) as p:
        zevm = exercise(p.web3)
    with anvil_node() as anvil:
        assert exercise(anvil) == zevm
    assert zevm[:3] == (0x12346, 1, "0x1") and int(zevm[3], 16) == 42
