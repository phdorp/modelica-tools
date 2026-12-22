# Vehicle slot example

Goal: demonstrate selecting and sweeping replaceable vehicle models. Spec: https://github.com/phdorp/modelica-tools/issues/138 and parent #130.

## Global constraints

Keep existing example and reference tests working; preserve the separate reference package. Run both test suites, mypy and isort.

## File structure

Modify the vehicle interface, model, wrapper, Python registry, examples tests and README; add SteeringLagVehicle.mo.

## Task 1: Demonstrate a slot

Interfaces: consume HydraZenRegistry.register_slot and SlotOption and ExperimentSweep.sweep_slots; expose vehicle options kinematic and steering_lag.

1. Add an ExperimentSweep test of turn_left sweeping vehicle options, asserting the lagged option has a smaller positive final heading than the instantaneous option. Run it; expected: failure because the slot is absent.
2. Move wheelbase to IKinematicVehicle and bind it on the wrapper's constrainedby clause. Implement SteeringLagVehicle with first-order steering lag, register both options with a typed tau default, and use Any for the nested parameter field.
3. Run the new test and existing example tests; expected: pass. Document registration, selecting and sweeping the options in examples/README.md.
4. Run full main and examples suites, mypy and isort; expected: pass. Commit with a conventional commit.

## Review focus

Default behavior and wheelbase binding; lag's initial condition; reference model compatibility; option parameter composition; command-line sweep.

## Handoff

Review the complete branch and hand off through finishing-a-development-branch.
