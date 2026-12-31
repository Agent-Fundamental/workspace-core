"""Contract checks and failures that must block an empty project."""
import shutil
import subprocess
import sys

import check_contracts as cc
import pytest
import yaml


def _x1(text, path="x.yaml"):
    return list(cc.x1_no_floating_image_tags(path, text))


def test_x1_flags_latest_and_missing_tag():
    for image in ("nginx:latest", "nginx", "nginx:", "registry.local:5000/app"):
        assert _x1(f"image: '{image}'")
        assert _x1(f"FROM {image}", "Dockerfile")
        assert _x1(f"from --platform=linux/amd64 {image}", "Dockerfile")
    assert _x1("image:\n  # pinned?\n  alpine:latest")
    assert not _x1("run: |\n  SELECT *\n  FROM users")
    assert not _x1("matrix:\n  image:\n    - alpine:3.20")
    assert _x1("matrix:\n  image:\n    - alpine:latest")
    assert _x1("dockerfile_inline: |\n  FROM alpine:latest")
    assert _x1("FROM alpine", "build/prod")
    assert not _x1("from pathlib import Path", "test_dockerfile.py")
    assert not _x1("#!/usr/bin/python3\nfrom pathlib import Path", "build/tool")
    assert _x1("run: |\n  cat <<EOF > Dockerfile\n  FROM alpine:latest\n  EOF")
    assert _x1("patches:\n  - patch: |\n      image: nginx:latest", "Kustomization")
    assert not _x1("shell: python\nrun: |\n  from pathlib import Path")
    assert _x1("  - image: 'quay.io/strimzi/kafka:latest'")


def test_x1_passes_pinned():
    assert not _x1("FROM scratch AS base\nFROM base as build\nFROM BUILD", "Dockerfile")
    assert not _x1("dockerfile_inline: |\n  FROM alpine:3 AS base\n  FROM base")
    assert _x1("FROM base AS builder\nFROM builder", "Dockerfile")
    assert _x1("image: scratch")
    assert _x1("run: |\n  cat <<A\n  FROM alpine:3 AS base\n  A\n  cat <<B\n  FROM base\n  B")
    for indent in ("", "  BUILD\n", "\tBUILD\n", "BUILD  \n"):
        assert _x1(f"FROM alpine:3\nRUN <<BUILD\ncat <<'TEXT'\n{indent}FROM scratch AS base\nTEXT\nBUILD\nFROM base", "Dockerfile")
    assert _x1("FROM alpine:3\nRUN <<-BUILD\nFROM scratch AS base\n\tBUILD\nFROM base", "Dockerfile")
    assert not _x1("""run: |
  cat <<'OUTER' > Dockerfile
  FROM alpine:3 AS base
  RUN <<BUILD
  echo ready
  BUILD
  FROM base
  OUTER
""")
    for image in ("nginx:1.27.1", "registry.local:5000/app:1.2.3", "app@sha256:0123abcd"):
        assert not _x1(f"image: {image}")
        assert not _x1(f"FROM --platform=$TARGETPLATFORM {image} AS base", "Dockerfile")


def test_every_rule_in_yml_has_evaluator():
    cc.validate_rulepack(cc.RULES_YML)


def _project(tmp_path):
    (tmp_path / "ci").mkdir()
    (tmp_path / "contracts").mkdir()
    shutil.copy(cc.__file__, tmp_path / "ci/check_contracts.py")
    path = tmp_path / "contracts/rules.yml"
    path.write_text(yaml.safe_dump({
        "version": 1,
        "scope_default": ["**/*.yaml", "**/*.yml"],
        "rules": [{"id": "X1-no-floating-image-tags"}],
        "waivers": {},
    }))
    return path


def _run(tmp_path):
    return subprocess.run([sys.executable, "ci/check_contracts.py"], cwd=tmp_path,
                          capture_output=True, text=True)


def test_empty_project_accepts_valid_rulepack(tmp_path):
    _project(tmp_path)
    result = _run(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 file(s)" in result.stdout


@pytest.mark.parametrize("kind", ["missing", "yaml", "null", "unknown", "empty_rules", "empty_scope", "waivers"])
def test_invalid_rulepack_blocks_even_without_target_files(tmp_path, kind):
    path = _project(tmp_path)
    if kind == "missing":
        path.unlink()
    elif kind == "yaml":
        path.write_text("rules: [")
    elif kind == "null":
        path.write_text("null")
    else:
        data = yaml.safe_load(path.read_text())
        if kind == "unknown":
            data["rules"][0]["id"] = "missing-evaluator"
        elif kind == "empty_rules":
            data["rules"] = []
        elif kind == "empty_scope":
            data["scope_default"] = []
        else:
            data["waivers"] = []
        path.write_text(yaml.safe_dump(data))
    result = _run(tmp_path)
    assert result.returncode != 0
    assert "FAIL" in result.stdout + result.stderr


def test_installed_gate_rejects_then_accepts_image(tmp_path):
    _project(tmp_path)
    deployment = tmp_path / "deployment.yml"
    deployment.write_text("image: nginx:latest\n")
    result = _run(tmp_path)
    assert result.returncode == 1 and "nginx:latest" in result.stdout
    deployment.write_text("image: nginx:1.26.1\n")
    result = _run(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_duplicate_rule_cannot_claim_two_checks():
    data = dict(cc.RULES_YML, rules=cc.RULES_YML["rules"] * 2)
    with pytest.raises(ValueError, match="duplicate"):
        cc.validate_rulepack(data)


def test_fixture_does_not_inherit_project_scope_or_waivers(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "RULES_YML", dict(cc.RULES_YML,
                        scope_default=["k8s/*.yaml"],
                        waivers={"X1-no-floating-image-tags": {"deployment.yml": "waived"}}))
    _project(tmp_path)
    (tmp_path / "deployment.yml").write_text("image: nginx:latest\n")
    assert _run(tmp_path).returncode == 1


@pytest.mark.parametrize("version", [True, 1.0, "1"])
def test_version_requires_integer(tmp_path, version):
    path = _project(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["version"] = version
    path.write_text(yaml.safe_dump(data))
    result = _run(tmp_path)
    assert result.returncode == 1
    assert "version: 1" in result.stdout


@pytest.mark.parametrize("duplicate", ["rules: []", "version: 2", "waivers: {}"])
def test_duplicate_yaml_mapping_key_is_rejected(tmp_path, duplicate):
    path = _project(tmp_path)
    path.write_text(path.read_text() + duplicate + "\n")
    result = _run(tmp_path)
    assert result.returncode == 1
    assert "duplicate mapping key" in result.stderr


@pytest.mark.parametrize("kind", ["file", "directory"])
def test_scope_rejects_symlink_outside_repository(tmp_path, kind):
    project = tmp_path / "project"
    project.mkdir()
    _project(project)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.yml").write_bytes(b"\xff")
    if kind == "file":
        (project / "linked.yml").symlink_to(outside / "secret.yml")
    else:
        (project / "linked").symlink_to(outside, target_is_directory=True)
    result = _run(project)
    assert result.returncode == 1
    assert "outside repository" in result.stdout
