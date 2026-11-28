#!/usr/bin/env python3
"""Independently inspect a fixed-Hartree linked trajectory, in execution order."""
import argparse
import json
import math
from pathlib import Path

from read_q28 import read_case


def _number(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError('nonfinite measurement')
    return value


def _max_rlg(data, expected):
    if set(data) != set(expected):
        raise ValueError('missing or unexpected residual components')
    values = [_number(x) for row in data.values() for x in row]
    if len(values) != 3 * len(expected) or any(x < 0 for x in values):
        raise ValueError('invalid R/L/G residuals')
    return max(values)


def assess(cases, rk_limit, sigma_limit, current_limit, charge_limit=None):
    """Assess already independently read cases; malformed chains are errors."""
    if not cases:
        return {'status': 'incomplete', 'reason': 'no maps'}
    measurements = []
    baseline_id, baseline_cuts = None, None
    previous_event, previous_profile, previous_axis = None, None, None
    for name, (event, current, _) in cases:
        if event.get('status') != 'completed' or event.get('exit_code') != 0:
            raise ValueError(f'{name}: map did not complete')
        identity, cuts = current['active_input_id'], current['z_nm']
        if baseline_id is None:
            baseline_id, baseline_cuts = identity, cuts
        elif identity != baseline_id or cuts != baseline_cuts:
            raise ValueError(f'{name}: input identity or physical cuts differ')
        receipt = event['linked_step']['receipt']
        if previous_event is not None:
            previous = previous_event['linked_step']['receipt']
            continuation = event['continuation']
            if (continuation['source_step'] != previous['step'] or
                    continuation['state_sha256'] != previous['state_sha256'] or
                    receipt['step'] != previous['step'] + 1):
                raise ValueError(f'{name}: broken checkpoint chain')
        axis = [_number(x) for x in event['linked_step']['energy_axis']]
        if len(axis) < 2 or any(a >= b for a, b in zip(axis, axis[1:])):
            raise ValueError(f'{name}: invalid energy axis')
        axis_unchanged = previous_axis is not None and axis == previous_axis
        profile = [_number(x) for x in current['current_density']]
        if len(profile) != len(cuts) or len(profile) < 2:
            raise ValueError(f'{name}: invalid current profile')
        metrics = event['metrics']
        rk = _number(metrics['weighted_rK'])
        if rk < 0:
            raise ValueError(f'{name}: negative residual')
        channel = _max_rlg(metrics['weighted_rSigma_channels_RLG'],
                           ('LO', 'acoustic', 'impurity', 'IFR', 'alloy'))
        boundary = _max_rlg(metrics['weighted_rSigma_boundaries_RLG'], ('left', 'right', 'mixed'))
        adaptation = event['linked_step'].get('energy_adaptation')
        if adaptation is None:
            inserted, probes, limited = None, None, None
        elif isinstance(adaptation, dict):
            inserted, probes, limited = adaptation['inserted_nodes'], adaptation['violating_probes'], adaptation['node_limit_reached']
            if type(inserted) is not int or inserted < 0 or type(probes) is not int or probes < 0 or type(limited) is not bool:
                raise ValueError(f'{name}: invalid adaptation evidence')
        else:
            raise ValueError(f'{name}: invalid adaptation evidence')
        charge = abs(_number(metrics['projected_fresh']['raw_lambda']) - 1)
        spread = max(profile) - min(profile)
        change = None if previous_profile is None else max(abs(a-b) for a,b in zip(profile, previous_profile))
        passed = (axis_unchanged and inserted == 0 and probes == 0 and not limited and rk <= rk_limit and
                  channel <= sigma_limit and boundary <= sigma_limit and spread <= current_limit and
                  change is not None and change <= current_limit and
                  (charge_limit is None or charge <= charge_limit))
        measurements.append({'case': name, 'step': receipt['step'], 'weighted_rK': rk,
            'max_channel_RLG': channel, 'max_boundary_RLG': boundary,
            'current_spread_A_cm2': spread, 'current_change_A_cm2': change,
            'raw_lambda_defect': charge, 'inserted_energy_nodes': inserted,
            'violating_probes': probes, 'node_limit_reached': limited,
            'energy_axis_unchanged': axis_unchanged, 'passes': passed})
        previous_event, previous_profile, previous_axis = event, profile, axis
    trailing = measurements[-3:]
    # A current change requires an additional preceding map.
    enough = len(measurements) >= 4
    evidence = enough and all(m['inserted_energy_nodes'] is not None for m in trailing)
    status = 'pass' if evidence and all(m['passes'] for m in trailing) else ('fail' if evidence else 'incomplete')
    return {'status': status, 'scope': 'fixed-Hartree iterative candidate only',
            'hartree_self_consistency': 'not assessed', 'physical_discretization_gate': 'not assessed',
            'thresholds': {'weighted_rK': rk_limit, 'max_channel_and_boundary_RLG': sigma_limit,
                           'current_spread_and_change_A_cm2': current_limit,
                           'optional_raw_lambda_defect': charge_limit, 'required_trailing_maps': 3},
            'input_id': baseline_id, 'maps': measurements}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('cases', nargs='+', help='checkpointed cases in chronological order, e.g. local step-01 ...')
    parser.add_argument('--rk', type=float, required=True, help='maximum weighted rK')
    parser.add_argument('--sigma', type=float, required=True, help='maximum channel and boundary R/L/G residual')
    parser.add_argument('--current', type=float, default=1.0, help='maximum current spread and change, A/cm²')
    parser.add_argument('--charge', type=float, help='optional maximum absolute raw lambda defect')
    args = parser.parse_args()
    limits = [args.rk, args.sigma, args.current] + ([] if args.charge is None else [args.charge])
    if any(not math.isfinite(x) or x < 0 for x in limits) or len(set(args.cases)) != len(args.cases):
        parser.error('thresholds must be finite and nonnegative; case names must be unique')
    try:
        cases = []
        for name in args.cases:
            result = json.loads((args.directory / f'{name}.json').read_text(encoding='utf-8'))
            if result.get('status') != 'completed' or result.get('exit_code') != 0:
                raise ValueError(f'{name}: map did not complete ({result.get("status")})')
            if not (args.directory / f'{name}.h5').is_file():
                raise FileNotFoundError(f'{name}: checkpoint is missing')
            cases.append((name, read_case(args.directory, name)))
        report = assess(cases, args.rk, args.sigma, args.current, args.charge)
    except FileNotFoundError as exc:
        report = {'status': 'incomplete', 'reason': str(exc)}
    except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
        report = {'status': 'technical_error', 'reason': str(exc)}
    print(json.dumps(report, indent=2, allow_nan=False))
    return {'pass': 0, 'fail': 1, 'incomplete': 2, 'technical_error': 3}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
