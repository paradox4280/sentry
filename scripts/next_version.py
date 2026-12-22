"""Print the next release version, or nothing when no release is due."""

import argparse
import re
import subprocess
import sys

LEVELS = ('patch', 'minor', 'major')
NO_RELEASE = {'docs', 'test', 'ci', 'chore', 'style', 'build', 'refactor'}

SUBJECT = re.compile(r'(?P<type>\w+)(\([^)]*\))?(?P<breaking>!)?:')
BREAKING_FOOTER = re.compile(r'^BREAKING[ -]CHANGE:', re.MULTILINE)
TAG = re.compile(r'v(\d+)\.(\d+)\.(\d+)')


def level_of(message: str) -> str | None:
    subject = SUBJECT.match(message)
    if BREAKING_FOOTER.search(message) or (subject and subject['breaking']):
        return 'major'
    kind = subject['type'].lower() if subject else None
    if kind == 'feat':
        return 'minor'
    return None if kind in NO_RELEASE else 'patch'


def bump_for(messages: list[str]) -> str | None:
    levels = [level for message in messages if (level := level_of(message))]
    return max(levels, key=LEVELS.index, default=None)


def next_version(current: str, level: str, *, explicit: bool = False) -> str:
    major, minor, patch = map(int, current.split('.'))
    # Before 1.0.0, going to 1.0.0 has to be asked for.
    if level == 'major' and major == 0 and not explicit:
        level = 'minor'
    if level == 'major':
        return f'{major + 1}.0.0'
    if level == 'minor':
        return f'{major}.{minor + 1}.0'
    return f'{major}.{minor}.{patch + 1}'


def git(*args: str) -> str:
    result = subprocess.run(
        ['git', *args], check=True, stdout=subprocess.PIPE, encoding='utf-8'
    )
    return result.stdout


def version_tags(option: str) -> list[str]:
    """Return the version tags --merged into or that --contains HEAD, in order."""
    tags = git('tag', option, 'HEAD').split()
    versions = [match for tag in tags if (match := TAG.fullmatch(tag))]
    versions.sort(key=lambda match: tuple(map(int, match.groups())))
    return [match[0] for match in versions]


def messages_since(tag: str | None) -> list[str]:
    # The commits a merge brings in are listed too, so the merge itself says nothing.
    commits = f'{tag}..HEAD' if tag else 'HEAD'
    log = git('log', commits, '--no-merges', '--format=%B%x00')
    return [message.strip() for message in log.split('\0') if message.strip()]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bump', choices=('auto', *LEVELS), default='auto')
    bump = parser.parse_args(argv).bump

    # Also true for a commit older than a release, when an old run is repeated.
    if released := version_tags('--contains'):
        if bump == 'auto':
            return
        sys.exit(f'This commit is already part of {released[0]}.')

    tag = next(reversed(version_tags('--merged')), None)
    level = bump_for(messages_since(tag)) if bump == 'auto' else bump
    if level:
        current = tag.removeprefix('v') if tag else '0.0.0'
        print(next_version(current, level, explicit=bump != 'auto'))


if __name__ == '__main__':
    main()
