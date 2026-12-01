import pytest

from dang.privacy.factory import build_account_deletion_executor
from dang.privacy.worker import DeletionSafetyError


class RpcFake:
    async def rpc(self, name, params):
        raise AssertionError("Disabled executor must not call the database")

    async def delete_auth_user(self, user_id):
        raise AssertionError("Disabled executor must not call Auth Admin")


@pytest.mark.asyncio
async def test_composed_executor_is_disabled_by_default():
    executor = build_account_deletion_executor(RpcFake())
    with pytest.raises(DeletionSafetyError, match="disabled"):
        await executor.process_one()
