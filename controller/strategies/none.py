"""Baseline: do nothing when the rate changes (plain CoDel / RED / Tail Drop)."""


class Strategy:
    def __init__(self, bottleneck, logger):
        self.bottleneck = bottleneck
        self.logger = logger

    def on_rate_change(self, old_mbit, new_mbit, when):
        pass

    def on_bottleneck_rate(self, mbps, when):
        pass
