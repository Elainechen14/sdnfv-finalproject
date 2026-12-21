# Run every target from WSL (the host), in the repo root.

IMAGE    ?= sdnfv-codel:dev
DATAPATH ?= kernel
CONFIG   ?= experiment/configs/fig7.yaml
MODULES  := openvswitch sch_htb sch_codel sch_red sch_netem
# HOST_UID/HOST_GID let the scripts give result files back to you instead of root.
# /etc/localtime makes folder names and timestamps use your local time, not UTC.
RUN_FLAGS = --rm --privileged -v "$(CURDIR)":/work -w /work -e DATAPATH=$(DATAPATH) \
            -e HOST_UID=$(shell id -u) -e HOST_GID=$(shell id -g) -e IMAGE=$(IMAGE) \
            $(if $(wildcard /etc/localtime),-v /etc/localtime:/etc/localtime:ro)
# Optional overrides for `make run`: AQM=pfifo|red|codel BUFFER=<packets>
# SCALE=<segment length factor, e.g. 0.2>
RUN_ARGS  = --config $(CONFIG) $(if $(AQM),--aqm $(AQM)) $(if $(BUFFER),--buffer $(BUFFER)) \
            $(if $(SCALE),--scale $(SCALE))

.PHONY: help check modules build smoke topotest bottlenecktest run fig7 sweep-codel-interval plot plot-codel-interval topo shell attach clean

help:
	@echo "make check          - check whether this machine meets the requirements"
	@echo "make build          - build the experiment image ($(IMAGE))"
	@echo "make smoke          - smoke test: Mininet, OVS and os-ken work together"
	@echo "make topotest       - topology + controller acceptance test"
	@echo "make bottlenecktest - bottleneck sanity test (ARGS=--quick for a short run)"
	@echo "make run            - one experiment, e.g. make run AQM=codel BUFFER=830"
	@echo "make fig7           - all six Fig. 7 runs (pfifo/red/codel x 830/10), about 35 min"
	@echo "make sweep-codel-interval - run the configured CoDel interval sweep"
	@echo "make plot           - draw results/fig7/fig7.png from the latest Fig. 7 runs"
	@echo "make plot-codel-interval - plot CoDel interval sweep results"
	@echo "make topo           - open the Mininet CLI on the experiment topology"
	@echo "make shell          - open a shell in a new container"
	@echo "make attach         - open another shell in the running container"
	@echo "make modules        - load kernel modules (the targets above do this for you)"
	@echo "make clean          - remove the image"
	@echo "Hosts without the OVS kernel module: add DATAPATH=user"

check:
	sudo bash scripts/check_host.sh

modules:
	@for m in $(MODULES); do \
		sudo modprobe $$m 2>/dev/null || echo "warning: could not load $$m"; \
	done

build:
	docker build -t $(IMAGE) -f docker/Dockerfile .

smoke: modules
	docker run $(RUN_FLAGS) $(IMAGE) bash scripts/smoke_test.sh

topotest: modules
	docker run $(RUN_FLAGS) $(IMAGE) python3 experiment/topo_test.py

bottlenecktest: modules
	docker run $(RUN_FLAGS) $(IMAGE) python3 experiment/bottleneck_test.py $(ARGS)

run: modules
	docker run $(RUN_FLAGS) $(IMAGE) python3 experiment/run.py $(RUN_ARGS)

fig7: modules
	@for aqm in pfifo red codel; do for buf in 830 10; do \
		docker run $(RUN_FLAGS) $(IMAGE) python3 experiment/run.py --config $(CONFIG) \
			--aqm $$aqm --buffer $$buf $(if $(SCALE),--scale $(SCALE)) || exit 1; \
	done; done

sweep-codel-interval: modules
	docker run $(RUN_FLAGS) $(IMAGE) python3 experiment/sweep_codel_interval.py \
		--config $(CONFIG) $(if $(BUFFER),--buffer $(BUFFER)) $(if $(SCALE),--scale $(SCALE))

plot:
	docker run $(RUN_FLAGS) $(IMAGE) python3 analysis/plot_fig7.py

plot-codel-interval:
	docker run $(RUN_FLAGS) $(IMAGE) python3 analysis/plot_codel_interval_sweep.py \
		--config $(CONFIG) $(if $(PLOT_NAME),--name $(PLOT_NAME)) $(if $(BUFFER),--buffer $(BUFFER))

topo: modules
	docker run -it --name sdnfv-codel $(RUN_FLAGS) $(IMAGE) python3 experiment/topo.py

shell: modules
	docker run -it --name sdnfv-codel $(RUN_FLAGS) $(IMAGE) bash

attach:
	docker exec -it sdnfv-codel bash

clean:
	docker image rm $(IMAGE)