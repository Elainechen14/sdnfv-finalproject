"""What the controller does when the bottleneck rate changes.

Pick a strategy with `make run STRATEGY=<name>` (SDNFV_STRATEGY); the default
is "none", plain CoDel. A strategy is a module in this folder that defines:

    class Strategy:
        def __init__(self, bottleneck, logger):
            # bottleneck: experiment/bottleneck.py Bottleneck for rtr-eth1
            # logger:     the controller's logger (goes to controller.log)

        def on_rate_change(self, old_mbit, new_mbit, when):
            # Called within about 20 ms of every rate change made by the
            # experiment runner ("oracle" signal). old_mbit is None at start.

        def on_bottleneck_rate(self, mbps, when):            # optional
            # Called on every port-statistics poll (default every 200 ms) with
            # the bottleneck output rate measured by the switch, for
            # strategies that detect rate drops themselves.

Useful calls on `bottleneck` (CoDel only):
    bottleneck.change_codel(interval_ms=25)     # hypothesis 1: shorter interval
    bottleneck.change_codel(limit=20)           # hypothesis 2: trim; Linux drops
                                                # the excess from the queue head
    bottleneck.stats()                          # backlog, qlen, drops, ...
"""
