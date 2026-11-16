from lppy.driver.plugin import LDPlugin
from lppy.plugins.runscript.keys import ExecButton
from lppy.plugins.runscript.keys import ExecSK


class RunScriptPlugin(LDPlugin):
    """Runs shell commands, optionally showing the result of a state command."""

    name = "runscript"

    def get_action_resolvers(self):
        return {
            "exec": ExecSK,
            "exec_button": ExecButton,
        }
