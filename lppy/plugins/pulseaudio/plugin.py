from lppy.driver.plugin import LDPlugin
from lppy.plugins.pulseaudio.keys import CycleSinksSK
from lppy.plugins.pulseaudio.keys import DefaultSinkSK
from lppy.plugins.pulseaudio.keys import MuteButton
from lppy.plugins.pulseaudio.keys import MuteSK
from lppy.plugins.pulseaudio.knobs import VolumeCK


class PulseAudioPlugin(LDPlugin):
    """Volume and mute of PulseAudio / PipeWire outputs, inputs and streams, and the default output."""

    name = "pulseaudio"

    def get_action_resolvers(self):
        return {
            "volume": VolumeCK,
            "default_sink": DefaultSinkSK,
            "cycle_sinks": CycleSinksSK,
            "mute": MuteSK,
            "mute_button": MuteButton,
        }
