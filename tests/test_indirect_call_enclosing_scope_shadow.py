"""A name captured from an enclosing function must not be resolved corpus-wide (#5217).

#4448 shadows a parameter of the callback that directly contains the reference
(`function (value) { save(value); }`). A nested function registered as its own
body (#3124) only carried that body's bindings, so a parameter or local of an
enclosing function — captured by the inner function, or an arrow param one
level down — was treated as free and became an INFERRED `indirect_call` to any
same-named function, including a non-exported one in a file nothing imports.
"""
from __future__ import annotations

from graphify.extract import extract

_HELPERS = (
    "async function value(r: Response): Promise<unknown> { return r.json(); }\n"
    "function item(): number { return 2; }\n"
    "function entry(): number { return 3; }\n"
)

_CONTROLLER = """\
angular.module('app').controller('ListCtrl', function ($scope, $ngConfirm) {
  // A: param of the immediate nested function
  $scope.a = function (value) {
    save(value);
  };
  // B: variable captured from an enclosing nested function
  $scope.remove = function (item) {
    $ngConfirm({
      buttons: { confirm: { action: function () { doDelete(item); } } }
    });
  };
  // C: arrow param captured one level down
  $scope.load = function (rows) {
    rows.forEach((entry) => {
      if (entry) { setTimeout(function () { show(entry); }); }
    });
  };
});
"""


def _extract(tmp_path, controller: str, helpers: str = _HELPERS):
    app = tmp_path / "app"
    web = tmp_path / "web"
    app.mkdir(exist_ok=True)
    web.mkdir(exist_ok=True)
    (app / "controller.js").write_text(controller)
    (web / "helpers.ts").write_text(helpers)
    r = extract(
        [app / "controller.js", web / "helpers.ts"],
        cache_root=tmp_path / "graphify-out",
        parallel=False,
    )
    lbl = {n["id"]: n["label"] for n in r["nodes"]}
    sf = {n["id"]: str(n.get("source_file", "")) for n in r["nodes"]}
    indirect = {
        (lbl.get(e["source"]), lbl.get(e["target"]), e.get("source_location"))
        for e in r["edges"]
        if e["relation"] == "indirect_call"
    }
    contains = {
        (lbl.get(e["target"]),)
        for e in r["edges"]
        if e["relation"] == "contains" and sf.get(e["target"], "").endswith("helpers.ts")
    }
    return indirect, contains


def test_captured_enclosing_names_are_not_corpus_references(tmp_path):
    # The issue's sample. Case A (`value`) already passed; B (`item`) and C
    # (`entry`) fabricated edges to the unimported helpers.
    indirect, contains = _extract(tmp_path, _CONTROLLER)
    assert contains == {("value()",), ("item()",), ("entry()",)}
    assert indirect == set(), indirect


def test_unbound_name_inside_the_nested_function_still_resolves(tmp_path):
    src = (
        "angular.module('app').controller('ListCtrl', function ($scope) {\n"
        "  $scope.remove = function (item) {\n"
        "    confirm(function () { doDelete(item); show(other); });\n"
        "  });\n"
        "});\n"
    )
    indirect, _ = _extract(
        tmp_path, src,
        helpers=_HELPERS + "function other(): number { return 4; }\n",
    )
    assert indirect == {("controller.js", "other()", "L3")}, indirect


def test_enclosing_const_captured_by_a_nested_function_is_not_a_reference(tmp_path):
    src = (
        "angular.module('app').controller('ListCtrl', function ($scope) {\n"
        "  $scope.remove = function () {\n"
        "    const item = 1;\n"
        "    confirm(function () { doDelete(item); });\n"
        "  });\n"
        "});\n"
    )
    indirect, _ = _extract(tmp_path, src)
    assert indirect == set(), indirect


def test_const_in_a_block_that_does_not_enclose_the_use_still_resolves(tmp_path):
    # #2822, in the file-scope callback shape: a block-scoped const must not
    # shadow a reference that sits outside that block.
    src = (
        "angular.module('app').controller('ListCtrl', function ($scope) {\n"
        "  if ($scope.flag) { const item = 1; }\n"
        "  $scope.remove = function () { confirm(function () { doDelete(item); }); };\n"
        "});\n"
    )
    indirect, _ = _extract(tmp_path, src)
    assert indirect == {("controller.js", "item()", "L3")}, indirect


def test_direct_parameter_shadow_is_unchanged(tmp_path):
    # Case A / #4448: the parameter of the function that contains the reference.
    src = "items.forEach(function (value) { save(value); });\n"
    indirect, _ = _extract(tmp_path, src)
    assert indirect == set(), indirect


def test_captured_names_stay_shadowed_on_a_warm_cache(tmp_path):
    import graphify.cache as cache

    # Schema 47 drops caches extracted before the enclosing-scope shadow.
    assert cache._AST_CACHE_SCHEMA >= 47
    assert _extract(tmp_path, _CONTROLLER)[0] == set()
    # Same cache root: the second run reads the warm AST cache.
    assert _extract(tmp_path, _CONTROLLER)[0] == set()
