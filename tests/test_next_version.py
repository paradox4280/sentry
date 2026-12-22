import os
import subprocess
from pathlib import Path

import pytest

from scripts.next_version import bump_for, main, next_version


@pytest.mark.parametrize(
    ('messages', 'level'),
    [
        (['feat: add status'], 'minor'),
        (['Feat(bot): add status'], 'minor'),
        (['fix: crash'], 'patch'),
        (['perf: faster'], 'patch'),
        (['Update README'], 'patch'),
        (['Merge branch main'], 'patch'),
        (['feat!: new config'], 'major'),
        (['refactor(api)!: rename route'], 'major'),
        (['fix: x\n\nBREAKING CHANGE: key renamed'], 'major'),
        (['docs: x', 'ci: x', 'test: x', 'chore(deps): x'], None),
        (['STYLE: x', 'build: x', 'refactor: x'], None),
        (['chore: x', 'fix: y', 'feat: z', 'docs: w'], 'minor'),
        (['docs: x\n\nfeat: only mentioned in the body'], None),
        ([], None),
    ],
)
def test_bump_for(messages: list[str], level: str | None) -> None:
    assert bump_for(messages) == level


@pytest.mark.parametrize(
    ('current', 'level', 'explicit', 'expected'),
    [
        ('1.2.3', 'patch', False, '1.2.4'),
        ('1.2.3', 'minor', False, '1.3.0'),
        ('1.2.3', 'major', False, '2.0.0'),
        ('0.1.5', 'major', False, '0.2.0'),
        ('0.1.5', 'major', True, '1.0.0'),
    ],
)
def test_next_version(current: str, level: str, explicit: bool, expected: str) -> None:
    assert next_version(current, level, explicit=explicit) == expected


def git(*args: str) -> None:
    subprocess.run(['git', *args], check=True, capture_output=True)


def commit(message: str) -> None:
    git('commit', '--allow-empty', '-m', message)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in [name for name in os.environ if name.startswith('GIT_')]:
        monkeypatch.delenv(name)
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    for role in ('AUTHOR', 'COMMITTER'):
        monkeypatch.setenv(f'GIT_{role}_NAME', 'Test')
        monkeypatch.setenv(f'GIT_{role}_EMAIL', 'test@example.invalid')
    monkeypatch.chdir(tmp_path)
    git('init', '-b', 'main')
    return tmp_path


def run(capsys: pytest.CaptureFixture[str], *args: str) -> str:
    main(list(args))
    return capsys.readouterr().out.strip()


def test_no_tag_starts_from_zero(repo, capsys) -> None:
    commit('feat: first')
    assert run(capsys) == '0.1.0'


def test_highest_tag_is_compared_as_numbers(repo, capsys) -> None:
    commit('feat: first')
    git('tag', 'v0.9.0')
    git('tag', 'v0.10.0')
    git('tag', 'v2.0.0-rc1')
    git('tag', 'nightly')
    commit('fix: second')
    assert run(capsys) == '0.10.1'


def test_tag_on_another_branch_is_ignored(repo, capsys) -> None:
    commit('feat: first')
    git('tag', 'v0.1.0')
    git('switch', '-c', 'other')
    commit('feat: elsewhere')
    git('tag', 'v5.0.0')
    git('switch', 'main')
    commit('fix: here')
    assert run(capsys) == '0.1.1'


def test_reads_full_messages_since_the_tag(repo, capsys) -> None:
    commit('feat!: already released')
    git('tag', 'v1.0.0')
    commit('fix: héllo ☃\n\nBREAKING CHANGE: dropped')
    commit('docs: later')
    assert run(capsys) == '2.0.0'


@pytest.mark.parametrize('message', [None, 'docs: readme'])
def test_nothing_due(repo, capsys, message: str | None) -> None:
    commit('feat: first')
    git('tag', 'v0.1.0')
    if message:
        commit(message)
    assert run(capsys) == ''


def test_explicit_bump(repo, capsys) -> None:
    commit('feat: first')
    git('tag', 'v0.1.0')
    commit('docs: readme')
    assert run(capsys, '--bump', 'patch') == '0.1.1'
    assert run(capsys, '--bump', 'major') == '1.0.0'


def test_explicit_bump_of_a_released_commit_fails(repo) -> None:
    commit('feat: first')
    git('tag', 'v0.1.0')
    with pytest.raises(SystemExit, match='already part of v0.1.0'):
        main(['--bump', 'patch'])


@pytest.mark.parametrize(
    ('message', 'expected'), [('docs: typo', ''), ('feat: x', '0.2.0')]
)
def test_merge_commits_do_not_count(repo, capsys, message: str, expected: str) -> None:
    commit('feat: first')
    git('tag', 'v0.1.0')
    git('switch', '-c', 'branch')
    commit(message)
    git('switch', 'main')
    git('merge', '--no-ff', '-m', 'Merge pull request #1 from x/branch', 'branch')
    assert run(capsys) == expected


def test_commit_older_than_a_release_is_not_released(repo, capsys) -> None:
    commit('feat: first')
    git('tag', 'v0.1.0')
    commit('fix: second')
    commit('feat: third')
    git('tag', 'v0.2.0')
    git('switch', '--detach', 'HEAD~1')
    assert run(capsys) == ''
