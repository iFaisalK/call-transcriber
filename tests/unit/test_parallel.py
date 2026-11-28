from call_transcriber.core.parallel import ENGINE_MEMORY, physical_memory, split_cores

GB = 1024 ** 3


def test_fast_runs_one_recording_per_core():
    assert split_cores(10, "fast", 64 * GB) == (10, 1)


def test_standard_and_best_run_two_cores_per_recording():
    assert split_cores(10, "standard", 64 * GB) == (5, 2)
    assert split_cores(8, "best", 64 * GB) == (4, 2)


def test_one_core_is_one_recording_at_a_time():
    assert split_cores(1, "standard", 64 * GB) == (1, 1)


def test_cores_that_do_not_divide_evenly_are_not_wasted():
    workers, threads = split_cores(7, "standard", 64 * GB)
    assert (workers, threads) == (3, 2)


def test_memory_limits_how_many_large_models_run_at_once():
    memory = 4 * ENGINE_MEMORY["best"]  # half of it may be used: room for two engines
    workers, threads = split_cores(16, "best", memory)
    assert workers == 2
    assert threads == 8  # the cores not given to more engines go to the ones that run


def test_at_least_one_recording_whatever_the_memory():
    assert split_cores(8, "best", 1 * GB)[0] == 1


def test_unknown_memory_does_not_limit():
    assert split_cores(8, "fast", None) == (8, 1)


def test_this_computers_memory_is_found():
    memory = physical_memory()
    assert memory is None or memory > GB
