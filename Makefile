# Run every target from WSL (the host), in the repo root.

IMAGE    ?= sdnfv-codel:dev
DATAPATH ?= kernel
MODULES  := openvswitch sch_htb sch_codel sch_red sch_netem
RUN_FLAGS = --rm --privileged -v "$(CURDIR)":/work -w /work -e DATAPATH=$(DATAPATH)

.PHONY: help check modules build smoke shell attach clean

help:
	@echo "make check   - check this machine's kernel (once per machine)"
	@echo "make build   - build the experiment image ($(IMAGE))"
	@echo "make smoke   - phase-1 smoke test inside the container"
	@echo "make shell   - open a shell in a new container"
	@echo "make attach  - open another shell in the running container"
	@echo "make modules - load kernel modules (smoke/shell do this for you)"
	@echo "make clean   - remove the image"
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

shell: modules
	docker run -it --name sdnfv-codel $(RUN_FLAGS) $(IMAGE) bash

attach:
	docker exec -it sdnfv-codel bash

clean:
	docker image rm $(IMAGE)
