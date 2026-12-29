"""Размеры матриц и варианты хранения нуля V843 на проверенном плане.

Запуск из корня проекта с Python Analysis
analysis/.venv/bin/python lab/next/iv50_budget.py PLAN/check.toml [PLAN/check.toml ...]
Все объёмы в байтах. Расчёт не изменяет план и не выдаёт допуск Runner.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def require(ok, label):
    if not ok:
        raise ValueError(f"iv50 budget: {label}")


def check_origin(origin, plan):
    """В первых планах нулевой порядок обозначался отсутствием ключа."""
    cfg = plan["configuration"]
    radial = origin.get("radial_order", 0)
    require(type(radial) is int and radial == cfg.get("bdd_radial_order", 0), "радиальная мера")
    keys = {"input_sha256", "prepare_history", "lattice_K", "voltage_per_period_V"}
    if keys.intersection(origin):
        require(keys <= origin.keys() and "radial_order" in origin
                and origin["input_sha256"] == plan["input_sha256"]
                and type(origin["prepare_history"]) is int
                and origin["prepare_history"] == plan["zero"]["prepare_history"]
                and origin["lattice_K"] == plan["passport"]["lattice_K"] == 50
                and origin["voltage_per_period_V"] == plan["passport"]["voltage_per_period_V"] == 0,
                "вход и подготовка нуля")


def checked_plan(path):
    """Проверить сам план через Analysis и привязку к роли из iv50_zero.jl."""
    from qcl_negf_results.equilibrium_bdd_layout import verify_bdd_plan

    directory = path.parent
    card = directory / "inputs/v843/case.toml"
    origin = tomllib.loads((directory / "origin.toml").read_text())
    raw = path.read_bytes()
    signature = hashlib.sha256(raw).hexdigest()
    require(signature == origin["check_sha256"], "check.toml SHA-256")
    plan = tomllib.loads(raw.decode())
    verified = verify_bdd_plan(card, path)
    require(path.read_bytes() == raw, "план изменился при чтении")
    cfg = plan["configuration"]
    check_origin(origin, plan)
    require(
        "zero" in verified["storage"] and "mass_storage" in plan["zero"],
        "требуется план equilibrium-causal-zero с измерением массы",
    )
    require(
        origin["profile"] == "v843-iv50-zero"
        and origin["scope"] == "diagnostic"
        and plan["passport"]["device"] == "dupont-v843"
        and plan["passport"]["lattice_K"] == 50,
        "вход V843, 50 К",
    )
    require(
        origin["interface"] == cfg["bdd_interface"]
        and origin["projection"] == ("coordinates" if cfg["bdd_coordinates"] else "Q23")
        and (cfg["bdd_coordinates"] or cfg["rank"] == 23)
        and {"M": 23, "F": 26}.get(origin["measure"]) == cfg["rings"]
        and cfg["gauss_orders"] == [1] * cfg["rings"],
        "роль плана",
    )
    return plan, origin


def column_work(n, rank, block, workers, refine=False):
    """Согласованный резерв linked_bdd_width_lines без источника и приёмника.

    n — все энергии исходного кольца. При удвоении вход остаётся на 24.
    Учитываются буферы каждого потока и обе смещённые решётки.
    """
    pairs = rank * (rank + 1) // 2
    shifts = 1 + int(refine)
    block = min(pairs, block)
    return (
        8 * n
        + 16 * pairs
        + 16
        * (
            18 * n * shifts
            + 6 * block * n
            + workers * ((15 + shifts) * block * n + 4 * rank**2 + 40 * pairs)
        )
    )


def energy_strips(n, pad, tile, rank, rings):
    """Цена перекрытия для одного поля на одной позиции со всеми кольцами.

    Полоса [a,b) читает [a,b+2*pad) в нумерации расширенного входа.
    У соседей общие 2*pad строк даже при tile < pad и неполном хвосте.
    Сохранение этих строк позволяет вычислить каждую строку лишь раз.
    """
    require(
        all(type(x) is int and x > 0 for x in (n, pad, tile, rank, rings))
        and tile <= n,
        "оси энергетической полосы",
    )
    count = (n + tile - 1) // tile
    row_bytes = 16 * rank**2 * rings
    return {
        "tile": tile,
        "strips": count,
        "last_tile": n - (count - 1) * tile,
        "overlap_rows": 2 * pad if count > 1 else 0,
        "input_rows_without_reuse": n + count * 2 * pad,
        "input_rows_with_reuse": n + 2 * pad,
        "full_field_bytes": (n + 2 * pad) * row_bytes,
        "strip_field_bytes": (tile + 2 * pad) * row_bytes,
    }


def strip_arrays(n, pad, tile, z, rank, rings):
    """Массивы скользящего окна и накопители одной позиции при V = 0."""
    def window(rows):
        # _bdd_strip_chain сохраняет green на двух линиях и в двух кинетиках.
        # У обеих линий есть diagonal, anti, у кинетик есть density, flow.
        size = (rows + 2 * pad) * rings
        parts = {
            "green_bytes": 4 * 16 * rank**2 * size,
            "diagonal_anti_bytes": 2 * 16 * (2 * z - 1) * size,
            "density_flow_bytes": 2 * 8 * (2 * z + 1) * size,
        }
        return {"tile": rows, "window_bytes": sum(parts.values()), **parts}

    # _bdd_strip_moments сохраняет потоки по всей мере до суммирования.
    moments = {
        "profiles": 4 * 8 * z * rings,
        "mass": 16 * rank**2 * rings,
        "current_bare": 2 * 8 * (z + 1) * n * rings,
        "upper": 8 * (z - 1) * n * rings,
        "rates": 2 * 8 * n * rings,
    }
    return {
        "direct": window(tile),
        "transfer": window(max(1, min(n, max(256, 2 * pad)) - 1)),
        "moment_arrays_bytes": moments,
        "moments_bytes": sum(moments.values()),
    }


def replay_data(matrix, q0, q, batch, width):
    """Логические обращения к большим матрицам за завершённый повтор полос."""
    batches = (q + batch - 1) // batch
    prepared_pair, pair = q0 * matrix, q * matrix
    gamma24 = prepared_pair // 2
    # _bdd_batch_store.load! строит дисперсию по всем позициям на каждый
    # пакет, а _width_batch_injections! читает лишь выбранные позиции.
    repeated = {
        "fine_gamma24": batches * gamma24,
        "free_fine_pair": batches * pair,
    }
    # SHA до и после повтора каждой пары, затем по одному проходу
    # match, emit, norms. В free ещё один match при проверке переноса.
    checks = {
        "restart_six_fields": (prepared_pair + pair) * 7 // 2,
        "restart_prepared_width": width,
        "initial_gamma_hash": gamma24,  # _equilibrium_binary перечитывает файл.
        "final_source_hashes": prepared_pair + pair,
        "strip_reference_hashes": 2 * 2 * pair,
        "strip_reference_match": 2 * pair,
        "strip_reference_emit": 2 * pair,
        "strip_reference_norms": 2 * pair,
        "strip_reference_transfer": pair,
    }
    # Для временного файла три эрмитовых поля и одно комплексное.
    # Читаем хешируемые байты при первом get, без отдельного прохода.
    packed = 5 * matrix // 2
    # При fresh=:position каждая полоса записывается один раз. Обе
    # подстановки читают её для match, norms, seal!, у free есть перенос.
    # Исходные пары для restart и построения следующего шага сохраняются.
    reference = sum(value for name, value in checks.items() if name.startswith("strip_reference_"))
    position_reads = {"match": 2 * pair, "norms": 2 * pair, "seal": 2 * pair, "transfer": pair}
    return {
        "batches_per_stage": batches,
        "last_batch": q - (batches - 1) * batch,
        "dispersion_reads_bytes": repeated,
        "dispersion_reads_total_bytes": sum(repeated.values()),
        "free_injection_reads_bytes": pair,
        "initial_pair_reads_bytes": prepared_pair,
        "initial_gamma_write_bytes": gamma24,
        "check_reads_bytes": checks,
        "check_reads_total_bytes": sum(checks.values()),
        "complex_batch_memory_bytes": 4 * batch * matrix,
        "fresh_position_scenario": {
            "position_disk_bytes": matrix,
            "writes_bytes": 2 * pair,
            "reads_by_operation_bytes": position_reads,
            "reads_bytes": sum(position_reads.values()),
            "replaced_reference_reads_bytes": reference,
            "check_reads_total_bytes": sum(checks.values()) - reference + sum(position_reads.values()),
        },
        "packed_file_scenario": {
            "batch_disk_bytes": packed * batch,
            "writes_bytes": 2 * packed * q,
            "fine_get_bytes": packed * q,
            "free_get_bytes": 2 * packed * q,
            "extra_hash_reads_bytes": 0,
            "reads_bytes": 3 * packed * q,
        },
    }


def _fresh_transport(plan, parent, target):
    """Два упакованных массива и U. Размеры трёх TOML берутся на передаче."""
    cfg = plan.get("configuration", {})
    if cfg.get("bdd_radial_order") != 2:
        return None
    src, dst = parent["options"], target["options"]
    same = ("subdivisions", "interpolation", "limiter", "area_order", "area_rule", "area_stencil")
    if (not src.get("packed_area") or not dst.get("packed_area")
            or any(src.get(k) != dst.get(k) for k in same)
            or any(v.get("width_mix", 1) != 1 for v in (src, dst))
            or dst.get("area_refine") or dst.get("compare_refinement")
            or dst.get("thermal_scattering") != "direct"):
        return None
    root = (dst["mode"] == "neutral" and dst.get("prepare_metric") == "root"
            and dst.get("prepare_history") == 3 and dst.get("prepare_steps", 0) >= 3
            and dst.get("area_rule") == "midpoint")
    free = dst["mode"] == "free" and not dst.get("prepare_steps")
    if not (root or free):
        return None
    s = parent["storage"]
    positions = s["area_positions"]
    require(positions == 2 * src["area_order"] > 0, "позиции входа")
    require(s["single_matrix"] == target["storage"]["single_matrix"], "размер входа")
    # single_matrix — одна комплексная матрица. Каждая из двух
    # эрмитовых инжекций хранится в половинном числе байтов.
    return positions * s["single_matrix"] + 8 * sum(cfg["cells"])


def stage_budget(plan):
    """Файлы Runner и рабочий диск для шага из сохранённого предшественника.

    План предварительно проверяет Analysis. В отдельном слоте остаются
    seed, предыдущий этап и текущий выход. Проверка повторяемости читает
    сводку и хеш массы первого возврата. Передача и архив считаются отдельно.
    """
    env, zero = plan["environment"], plan["zero"]
    stages, mass = zero["stages"], zero["mass_storage"]
    runner = {
        "memory": zero["required_memory_bytes"],
        "disk": zero["required_disk_bytes"],
        "stages": {
            "seed": {
                "memory": env["required_memory_bytes"],
                "disk": env["required_disk_bytes"],
            }
        },
    }
    for key, stage in stages.items():
        extra = mass if stage["options"]["mode"] == "free" else {}
        runner["stages"][key] = {
            "memory": stage["memory_bytes"] + extra.get("memory_bytes", 0),
            "disk": stage["disk_bytes"] + extra.get("disk_bytes", 0),
        }
    require(
        runner["memory"] == max(t["memory"] for t in runner["stages"].values())
        and runner["disk"] == sum(t["disk"] for t in runner["stages"].values()),
        "сумма по этапам",
    )
    sizes = runner["stages"]
    workspace = {"seed": sizes["seed"]["disk"]}
    for key, stage in stages.items():
        parent = stage["previous"]
        require(not parent or parent in stages, "нет предыдущего этапа")
        workspace[key] = sizes["seed"]["disk"] + sizes[key]["disk"]
        if parent:
            workspace[key] += sizes[parent]["disk"]
    runner["workspace_by_stage"] = workspace
    runner["peak_workspace"] = max(workspace.values())
    compact = workspace.copy()
    payloads = {}
    for key, stage in stages.items():
        parent = stage["previous"]
        if parent:
            data = _fresh_transport(plan, stages[parent], stage)
            if data is not None:
                payloads[key] = data
                compact[key] += data - sizes[parent]["disk"]
    if payloads:
        runner["transport_arrays"] = payloads
        runner["workspace_without_receipts"] = compact
        runner["peak_without_receipts"] = max(compact.values())
    return runner


def budget(plan, *, batch=1, block=2, workers=1, tile=57):
    """План Runner и расчёт отдельных массивов в последовательных фазах."""
    env, zero = plan["environment"], plan["zero"]
    stages, dim = zero["stages"], plan["dimensions"]
    z, r, k = dim["cells"], dim["rank"], dim["rings"]
    threads = env["julia_threads"]
    fine, base = stages["free"]["storage"], stages["base"]["storage"]
    q, q0 = fine["area_positions"], base["area_positions"]
    settings = plan["bdd_layout"]["settings"]
    m = stages["free"]["options"]["subdivisions"]
    n, pad = (m * settings[key]["applied"] for key in ("working_nodes", "pad"))
    full, pairs, b = n + 2 * pad, z * (z + 1) // 2, r * (r + 1) // 2
    groups = plan["passport"]["acoustic"]["shifts"] + 2
    require(
        all(type(x) is int and x > 0 for x in (batch, block, workers))
        and batch <= q
        and block <= b
        and workers <= threads,
        "batch, block или workers",
    )
    matrix, padded = 16 * r * r * n * k, 16 * r * r * full * k
    width = 8 * b * n * q0 * k
    depth = zero["prepare_history"]
    prepared = stages["prepared"]["storage"]
    require(
        (q0, q, m) == (24, 48, 2)
        and matrix == fine["single_matrix"]
        and width == prepared["prepare_triangle"],
        "оси и размер треугольника",
    )

    # equilibrium_causal_area.jl. Пять эрмитовых полей и комплексное h.
    # Одна пара упакованных n,p занимает столько же, сколько одна плотная матрица.
    pair = matrix * q
    phase = matrix * 7 // 2
    require(
        fine["disk"] == phase * q + 16 * z + 32 * z * k + 4096 * q, "размер шести полей"
    )
    thermal = env["matsubara_storage"]
    field = env["field_storage"]
    seed = env["required_disk_bytes"] - field["disk"] + field["single_matrix"]
    mass = zero["mass_storage"]
    # Сценарий с центральной копией входа, итоговой Γ24 и массой каждого шага.
    # Учитываем только одну копию повторяемых выходных n,p после точной сверки.
    # После контрольного прямого шага мнимая часть Γ мала, но ненулевая.
    # Храним эрмитову сумму обеих фактических инжекций без проекции.
    direct_width = matrix * q0 // 2
    masses = sum(row["options"]["mode"] == "free" for row in stages.values())
    checkpoint = seed + direct_width + prepared["prepare_log"] + masses * mass["disk_bytes"]
    disk = {
        "seed_with_summary_reserve": seed,
        "prepared_gamma24": width,
        "direct_hermitian_gamma24": direct_width,
        "gamma48_real": 2 * width,
        "hermitian_width48": pair // 2,
        "fresh24": matrix * q0,
        "free_input": pair,
        "free_output": pair,
        "free_input_and_output": 2 * pair,
        "six_fields_per_phase": phase,
        "batch_scratch": phase * batch,
        "archive_two_pairs": checkpoint + 2 * pair,
        "archive_one_pair": checkpoint + pair,
        "history_spill": depth * width,
        "cauchy_input_one_ring": 16 * b * n * q,
        "cauchy_output_r_h_per_batch": 3 * matrix * batch // 2,
    }
    # Потоковое чтение предыдущего поколения возможно только при повторяемом
    # источнике. До его проверки и независимого чтения нужны обе пары.
    split = {
        "workspace_seed_width_batch": checkpoint + phase * batch,
        "workspace_with_hermitian_width48": checkpoint + phase * batch + pair // 2,
        "archive_two_pairs": 2 * pair,
        "archive_one_pair_plus_new_batch": pair + matrix * batch,
        "archive_one_pair_with_replay_batch": pair + 2 * matrix * batch,
        "batches": (q + batch - 1) // batch,
    }
    # Отдельные счётчики для операций, которые могут не перекрываться.
    # Восстановление _bdd_restore!: G, пять каналов used, верх и низ.
    restored = thermal["sources"] * 6 // 10 + 2 * field["single_matrix"]
    covariance = 8 * z * z * (groups + 1) * (k * (k + 1) // 2)
    common = env["la_storage"]["kernel"] + covariance + 16 * z * z * k * k
    retained = restored + common
    # thermal_contour._contour_plan, field_scattering._field_scatter_plan.
    c = 8 * pairs * k * k * groups
    rows = fine["tile_rows"]
    scatter = c + 32 * pairs * k * rows + 32 * n * groups
    # В _area_transfer на одну строку меньше.
    checking = scatter - 32 * pairs * k
    # Две локальные линии и две кинетики _field_chain. Полные G,L,P,Y с запасом.
    diag, kinetic = 16 * (2 * z - 1) * full * k, 8 * (2 * z + 1) * full * k
    contacts = fine["thread_contacts"]
    both = 4 * padded + 2 * diag + 2 * kinetic
    lower = 3 * padded + diag + 2 * kinetic + 16 * (z - 1) * full * k
    # В момент вызова _field_energy_inject сохраняются lo и hi.anti.
    # Учитываем также временные суммы n+p для норм и матрицу верхней проверки.
    direct = max(
        5 * matrix + both + contacts, 6 * matrix + lower + scatter, 8 * matrix + lower
    )
    # _area_transfer заново читает четыре поля. В direct остаются 4 used и 2 fresh.
    # Изменённый шаг разбиения проверяется прямым оператором обеих кинетик.
    transfer = max(11 * matrix + both + contacts, 12 * matrix + both + checking)
    # _width_prepare_plan: два полных буфера W и sigma, A с запасом, локальные
    # наблюдения и вещественный буфер свёртки. Две производные на поток.
    history = (2 + int(depth > 0) + depth) * width
    N = n * q0
    per_worker = 8 * N * (2 * b + 6) + 32 + 8 * r * r
    derivatives = min(k, threads) * per_worker
    real_scatter = c + 8 * pairs * k * rows + 16 * n * groups
    width_work = (
        2 * matrix
        + padded
        + diag
        + kinetic
        + real_scatter
        + 8 * N * (z + 1)
        + 48 * (N + 1)
        + max(contacts, derivatives)
    )
    one_worker_work = (
        width_work - max(contacts, derivatives) + max(contacts, per_worker)
    )
    # Нижний контур field_zero.jl. История содержит 7 пар комплексных
    # треугольников, при заполнении следующие два выделяются до popfirst!.
    old = field["single_matrix"]
    old_history = 16 * 16 * b * (n // m) * k
    lower_seed = (
        common
        + thermal["dump"]
        + thermal["sources"]
        + old_history
        + 3 * old
        + 3 * (padded // m)
        + c
        + 16 * pairs * k * (full // m)
    )
    # Удвоение на входах 24, затем свободная подстановка на 48. Следующий
    # расчёт не требует одновременного размещения предыдущих рабочих буферов.
    line24 = column_work(N, r, block, workers)
    line48 = column_work(n * q, r, block, workers)
    doubling = column_work(N, r, block, workers, True)
    # Отдельный повтор по уже проверенному нулю. Здесь резерв Runner
    # остаётся консервативным даже при отсутствии выходных шести полей.
    # Четыре поля на пакет, две копии на позицию, одно упакованное
    # кольцо Γ48, четыре поля на кольцо пакета и рабочие копии кольца.
    batch_cost = {
        "seed_and_operators": stages["free"]["memory_bytes"] - fine["memory"],
        "direct_and_transfer": fine["memory"] - fine["kernels"],
        "positions": matrix * (4 * batch + 2),
        "ring_and_copies": matrix // k * (q // 2 + 4 * batch + 6),
        "dispersion": max(doubling, line48),
    }
    replay = {
        "memory_bytes": sum(batch_cost.values()),
        "additional_disk_bytes": direct_width + 2**20,
        "parts_bytes": batch_cost,
        "ring_passes_per_stage": k * ((q + batch - 1) // batch),
        "requires_reference": True,
        "data": replay_data(matrix, q0, q, batch, width),
    }
    mass_phase = retained + mass["memory_bytes"]
    radial = fine.get("radial_buffers", 0)
    live = {
        "seed_lower": lower_seed,
        "centre_direct": retained + direct + 4 * matrix,
        "base_direct": retained + radial + direct + 2 * matrix,
        "prepare": retained + history + width_work,
        "prepare_history_on_disk": retained + history - depth * width + width_work,
        "prepare_history_on_disk_serial_dispersion": retained
        + history
        - depth * width
        + one_worker_work,
        "prepared_direct": retained + radial + width + direct,
        "fine_direct": retained + radial + direct,
        "free_direct": retained + radial + direct,
        "free_transfer": retained + radial + transfer,
        "mass_single_worker_reserve": mass_phase,
        "prepared_columns": retained + width + line24,
        "refine_columns": retained + 16 * b * N + doubling,
        "free_columns": retained + 16 * b * n * q + line48,
    }
    peak = max(
        (key for key in live if not key.startswith("prepare_history_on_disk")),
        key=live.get,
    )
    # Analysis вычисляет _relative(a,b) на всём кольце, удерживая W,D,F.
    # В _quadrature и _scatter одновременно живут пять распакованных
    # эрмитовых полей, G,Y,L,P и два выхода с обеими внешними полосами.
    # Здесь не учтены h из memmap и рабочие копии NumPy.
    analysis = {
        "ring_comparison": 6 * (matrix // k) * q,
        "direct_phase": 5 * matrix + 6 * padded,
    }
    runner = stage_budget(plan)
    return {
        "axes": {
            "rank": r,
            "rings": k,
            "energy": n,
            "pad": pad,
            "positions": q,
            "depth": depth,
            "threads": threads,
            "batch": batch,
            "block": block,
            "column_workers": workers,
        },
        "runner": runner,
        "batch_replay": replay,
        "energy_strips": energy_strips(n, pad, tile, r, k),
        "strip_arrays": strip_arrays(n, pad, tile, z, r, k),
        "disk_bytes": disk,
        "split_storage": split,
        "active_bytes": live,
        "analysis_arrays_bytes": analysis,
        "largest_modelled_stage": peak,
        "components_bytes": {
            "matrix": matrix,
            "padded": padded,
            "restore": restored,
            "operators": common,
            "scatter": scatter,
            "transfer_scatter": checking,
            "preparation_states": history,
            "preparation_work": width_work,
            "columns24": line24,
            "columns_refine": doubling,
            "columns48": line48,
        },
    }


def estimate(path, **options):
    plan, origin = checked_plan(path)
    return dict(
        file=str(path),
        origin=origin,
        versions=plan["versions"],
        **budget(plan, **options),
    )


def table(cases):
    print("ГиБ. Расчёт массивов без измерения RSS и допуска Runner")
    print(
        "Вход                 План ОЗУ   Диск   Γ24   Подготовка   Перенос   Одна пара   Две пары"
    )
    for row in cases:
        axes, runner = row["axes"], row["runner"]
        disk, active = row["disk_bytes"], row["active_bytes"]
        origin = row["origin"]
        name = f"{origin['measure']} r{axes['rank']} d{axes['depth']} {origin['interface']}"
        print(
            f"{name:<22} {runner['memory'] / 2**30:6.1f} {runner['disk'] / 2**30:6.1f}"
            f" {disk['direct_hermitian_gamma24'] / 2**30:5.1f} {active['prepare'] / 2**30:11.1f}"
            f" {active['free_transfer'] / 2**30:9.1f} {disk['free_input'] / 2**30:11.1f}"
            f" {disk['free_input_and_output'] / 2**30:10.1f}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", nargs="+", type=Path)
    parser.add_argument(
        "--batch", type=int, default=1, help="позиций во временном буфере"
    )
    parser.add_argument("--block", type=int, default=2, help="пар на блок Коши")
    parser.add_argument("--workers", type=int, default=1, help="потоков на ядро Коши")
    parser.add_argument("--tile", type=int, default=57, help="внутренних строк в энергетической полосе")
    parser.add_argument(
        "--table", action="store_true", help="краткая таблица вместо JSON"
    )
    args = parser.parse_args()
    try:
        cases = [
            estimate(path, batch=args.batch, block=args.block, workers=args.workers, tile=args.tile)
            for path in args.plans
        ]
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    if args.table:
        table(cases)
        return
    print(
        json.dumps(
            {
                "scope": "diagnostic",
                "unit": "bytes",
                "admission": False,
                "rss_measured": False,
                "io_measured": False,
                "notes": [
                    "Оценка численных массивов без Julia, GC, библиотек и буферов ОС.",
                    "Чтения и записи крупных полей логические. Временный файл рассмотрен отдельно.",
                    "versions указывает версию исходного плана. Окно и накопители рассчитаны по модели полос.",
                    "Вариант с одной парой требует доказанного точного повтора обоих поколений.",
                    "Раздельные тома требуют проверенной передачи и отдельного резерва для возврата.",
                ],
                "cases": cases,
            },
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "analysis/src"))
    main()
