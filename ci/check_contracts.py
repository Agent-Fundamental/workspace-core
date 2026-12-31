#!/usr/bin/env python3
"""Evaluate contracts/rules.yml against explicit files or its configured scope."""
import glob
import pathlib
import re
import sys

import yaml

class RulepackLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        keys = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in keys:
                    raise yaml.constructor.ConstructorError(None, None, "duplicate mapping key", key_node.start_mark)
                keys.add(key)
            except TypeError:
                raise yaml.constructor.ConstructorError(None, None, "unhashable mapping key", key_node.start_mark)
        return super().construct_mapping(node, deep=deep)


ROOT = pathlib.Path(__file__).resolve().parent.parent
try:
    RULES_YML = yaml.load((ROOT / "contracts/rules.yml").read_text(), Loader=RulepackLoader)
except (OSError, yaml.YAMLError) as exc:
    sys.exit(f"FAIL contracts/rules.yml - {exc}")

FROM_RE = re.compile(r"^[ \t]*FROM(?![ \t]+\S+[ \t]+import\b)[ \t]+(?:--platform=\S+[ \t]+)?"
                     r"['\"]?([^'\"\s#]+)['\"]?(?:[ \t]+AS[ \t]+([\w.-]+))?", re.M | re.I)
HEREDOC = re.compile(r"""(?<!<)<<(?!<)(?P<strip>-)?[ \t]*['"]?(?P<end>[\w.-]+)['"]?[^\n]*\n"""
                     r"(?P<body>.*?)^(?(strip)\t*)(?P=end)\r?$", re.M | re.S)
DOCKER_HEREDOC = re.compile(r"^[ \t]*(?i:RUN|COPY|ADD)\b[^\n]*?" + HEREDOC.pattern, re.M | re.S)


def docker_images(text):
    stages = {"scratch"}
    for image, alias in FROM_RE.findall(DOCKER_HEREDOC.sub("", text)):
        if image.lower() not in stages:
            yield image
        if alias:
            stages.add(alias.lower())


def images(path, text):
    file = pathlib.Path(path)
    suffix = file.suffix.lower()
    if suffix not in (".yaml", ".yml") and file.name != "Kustomization":
        if suffix not in (".py", ".json", ".md", ".sql", ".sh"):
            yield from docker_images(text)
        return
    try:
        nodes = list(yaml.compose_all(text, Loader=yaml.BaseLoader))
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError("Invalid YAML in " + str(path)) from exc
    seen = set()
    while nodes:
        node = nodes.pop()
        if node in seen:
            continue
        seen.add(node)
        if isinstance(node, yaml.SequenceNode):
            nodes.extend(node.value)
        if isinstance(node, yaml.MappingNode):
            for key, value in node.value:
                nodes.append(value)
                if key.value == "image":
                    items = value.value if isinstance(value, yaml.SequenceNode) else [value]
                    for item in items:
                        if isinstance(item, yaml.ScalarNode):
                            yield item.value.strip()
                if not isinstance(value, yaml.ScalarNode):
                    continue
                if key.value == "dockerfile_inline":
                    yield from docker_images(value.value)
                if key.value == "run":
                    for block in HEREDOC.finditer(value.value):
                        yield from docker_images(block["body"])
                if key.value == "patch" and file.stem.lower() == "kustomization":
                    yield from images("patch.yaml", value.value)


def x1_no_floating_image_tags(path, text):
    for img in images(path, text):
        if "@sha256:" in img:
            continue
        name, _, tag = img.rpartition(":")
        if not name or "/" in tag or tag == "latest" or not tag:
            yield f"image '{img}' does not pin a tag"


RULES = {"X1-no-floating-image-tags": x1_no_floating_image_tags}


def validate_rulepack(data):
    if (not isinstance(data, dict) or type(data.get("version")) is not int
            or data["version"] != 1):
        raise ValueError("rulepack must be a mapping with version: 1")
    scope = data.get("scope_default")
    if not isinstance(scope, list) or not scope or any(not isinstance(s, str) or not s for s in scope):
        raise ValueError("scope_default must contain at least one file pattern")
    for pattern in scope:
        if pathlib.Path(pattern).is_absolute() or ".." in pathlib.Path(pattern).parts:
            raise ValueError("scope_default patterns must stay within the repository")
    rules = data.get("rules")
    if not isinstance(rules, list) or not rules:
        raise ValueError("rules must contain at least one rule")
    seen = set()
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("id"), str):
            raise ValueError("each rule must have an id")
        rid = rule["id"]
        if rid not in RULES:
            raise ValueError(f"{rid}: no evaluator registered")
        if rid in seen:
            raise ValueError(f"{rid}: duplicate rule")
        seen.add(rid)
    waivers = data.get("waivers", {})
    if waivers is None:
        waivers = {}
    if not isinstance(waivers, dict):
        raise ValueError("waivers must be a mapping")
    for rid, paths in waivers.items():
        if rid not in seen or not isinstance(paths, dict):
            raise ValueError("waivers must map enabled rules to file paths and reasons")
        if any(not isinstance(path, str) or not isinstance(reason, str) or not reason.strip()
               for path, reason in paths.items()):
            raise ValueError("each waiver must have a file path and a nonempty reason")


def _rel(path):
    p = pathlib.Path(path).resolve()
    if not p.is_relative_to(ROOT):
        raise ValueError("file resolves outside repository")
    return str(p.relative_to(ROOT))


def check(path):
    rel = _rel(path)
    text = (ROOT / rel).read_text()
    fails = []
    for rule in RULES_YML["rules"]:
        rid = rule["id"]
        fn = RULES.get(rid)
        if fn is None:
            fails.append(f"{rid}: no evaluator registered")
            continue
        if rel in ((RULES_YML.get("waivers") or {}).get(rid) or {}):
            continue
        fails += [f"{rid}: {msg}" for msg in fn(rel, text)]
    return fails


def main(argv):
    try:
        validate_rulepack(RULES_YML)
        files = argv or [
            f for pat in RULES_YML["scope_default"]
            for f in glob.glob(str(ROOT / pat), recursive=True)
            if pathlib.Path(f).is_file()
            and not {"contracts", "ci", ".git"}.intersection(pathlib.Path(f).relative_to(ROOT).parts)
        ]
        bad = 0
        for f in sorted(set(files)):
            for msg in check(f):
                print(f"FAIL {_rel(f)} - {msg}")
                bad += 1
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"FAIL contracts - {exc}")
        return 1
    print(f"{'FAIL' if bad else 'OK'} {len(RULES_YML['rules'])} rule(s), {len(set(files))} file(s), {bad} violation(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
