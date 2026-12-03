"""Finding transcripts: main, subagent and workflow files, never symlinks or workflow journals."""

from __future__ import annotations

import os
from datetime import UTC, datetime

from ccs.stat.ingest.discover import discover

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


def test_discover_classifies_main_subagent_and_workflow_files(fake_claude):
    s = fake_claude.session("/work/alpha")
    s.prompt(T)
    agent = s.subagent("Explore")
    agent.task_prompt(T)
    flow = s.workflow("wf_run1")
    flow.task_prompt(T)
    other = fake_claude.session("/work/beta")
    other.prompt(T)

    found = discover(fake_claude.root)

    assert [tf.path for tf in found] == sorted([s.path, agent.path, flow.path, other.path], key=str)
    by_path = {tf.path: tf for tf in found}
    rows = {path: (tf.kind, tf.session_id, tf.agent_id, tf.run_id) for path, tf in by_path.items()}
    assert rows == {
        s.path: ("main", s.session_id, None, None),
        other.path: ("main", other.session_id, None, None),
        agent.path: ("subagent", s.session_id, agent.agent_id, None),
        flow.path: ("workflow", s.session_id, flow.agent_id, "wf_run1"),
    }
    st = os.stat(s.path)
    main = by_path[s.path]
    assert (main.inode, main.size, main.mtime_ns) == (st.st_ino, st.st_size, st.st_mtime_ns)


def test_discover_skips_symlinks_and_journal_files(fake_claude):
    first = fake_claude.session("/work/alpha")
    first.prompt(T)
    agent = first.subagent()
    agent.task_prompt(T)
    flow = first.workflow("wf_run1")
    flow.task_prompt(T)
    (flow.path.parent / "journal.jsonl").write_text('{"type":"started"}\n')
    resumed = fake_claude.session("/work/alpha")
    resumed.prompt(T)
    fake_claude.symlink_agent(agent, resumed)
    project = first.path.parent
    (project / "linked.jsonl").symlink_to(first.path)
    (project / "folder.jsonl").mkdir()
    (fake_claude.root / "projects" / "linked-project").symlink_to(project, target_is_directory=True)

    paths = {tf.path for tf in discover(fake_claude.root)}

    assert paths == {first.path, agent.path, flow.path, resumed.path}


def test_discover_reads_agent_type_from_meta_json(fake_claude):
    s = fake_claude.session()
    s.prompt(T)
    explore = s.subagent("Explore")
    explore.task_prompt(T)
    flow = s.workflow("wf_run1", agent_type="reviewer")
    flow.task_prompt(T)
    broken = s.subagent("Plan")
    broken.task_prompt(T)
    broken.path.with_suffix(".meta.json").write_text("{not json")
    bare = s.subagent()
    bare.task_prompt(T)
    bare.path.with_suffix(".meta.json").unlink()

    types = {tf.path: tf.agent_type for tf in discover(fake_claude.root)}

    assert types == {s.path: None, explore.path: "Explore", flow.path: "reviewer", broken.path: None,
                     bare.path: None}


def test_discover_names_files_by_the_real_path_of_the_config_folder(fake_claude, tmp_path):
    s = fake_claude.session()
    s.prompt(T)
    agent = s.subagent()
    agent.task_prompt(T)
    link = tmp_path / "linked-claude"
    link.symlink_to(fake_claude.root, target_is_directory=True)

    assert [tf.path for tf in discover(link)] == [tf.path for tf in discover(fake_claude.root)] == [s.path,
                                                                                                    agent.path]


def test_discover_without_a_projects_folder_finds_nothing(tmp_path):
    assert discover(tmp_path / "missing") == []
    (tmp_path / "empty").mkdir()
    assert discover(tmp_path / "empty") == []
