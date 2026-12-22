"""Check the layout of README badges."""

from __future__ import annotations

from typing import TYPE_CHECKING

from compwa_policy.utilities import CONFIG_PATH
from compwa_policy.utilities.check_hook import check_hook
from compwa_policy.utilities.readme import ModifiableReadme

if TYPE_CHECKING:
    from compwa_policy import Arguments
    from compwa_policy.utilities.check_hook import CheckContext
    from compwa_policy.utilities.session import Session


@check_hook(group="repo", paths=[CONFIG_PATH.readme])
def check(session: Session, _args: Arguments, _ctx: CheckContext) -> None:
    session.get(ModifiableReadme).group_header_badges()
