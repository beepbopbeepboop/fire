#!/usr/bin/env python3
"""`eval_eq_mojo`: the AST-evaluation bridge for a comparison-only body.

The arm64 proof of a straight-line, always-returning, loop-free function rests
on ONE theorem:

    theorem eval_eq_mojo (n : UInt64) :
      evalFunc ast (fun name arg => if name = "f" then mojo arg else 0) [n]
        = mojo n

`evalFunc`'s third argument is the model's ARGUMENT LIST: `MojoFunc.mk` carries
the source's parameter NAMES and `evalFunc` the model's argument values, and
the i-th name binds the i-th value (`MojoEnv`, whose two lemmas say so).  It
was one `UInt64` while the bridge bound one name; the list is what makes a
two-parameter model's AST faithful, and `_go_apply` applies one at its own
arity (`formal/model.py::entry_arity` is the reader both generators use).

The bridge is proved by splitting on the function's own conditions (`by_cases h0 : <cond>`)
and then letting `simp` close the goal.  That only works if the `by_cases`
hypothesis IS the `if` test in the goal, and for a **signed** comparison there
are two renderings of it:

  * the generator's `_cmp_go` spells the condition as the sign-flipped
    two's-complement word order, `(l ^^^ 0x8000…) < (r ^^^ 0x8000…)`;
  * `evalExpr` in `lib/ProofLib.lean` spells the same comparison as
    `sKey l < sKey r`, because `sKey` is that sign flip by name.

`by_cases` produces the first and the goal contains the second, so unless
`sKey` is in the simp set the two never meet definitionally: the `if` inside
the AST evaluation cannot be discharged by the hypothesis that decided it, and
the bridge is unprovable.  Ten of the forty-five `formal/examples/` were in
exactly that state (`absval`, `bigconst`, `condassign`, `condassign2`,
`deepif`, `elif3`, `ifonly`, `ifonly2`, `ifparam`, `twoifs` — every one of them
an `if` on a comparison and nothing else).  The x86-64 generator has carried
`sKey` in this simp set for the same reason.

The Lean half is skipped, loudly, when Lean or the built `lib/ProofLib.olean`
is absent; the text half runs either way, because a generator that emits a
bridge with no `sKey` in its simp set is wrong whether or not Lean is here to
say so.

    python3 test_formal_eval_eq_mojo_bridge.py [-v]
"""
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PROOF_GEN = os.path.join(HERE, "formal", "arm64_proof_gen.py")
PROOFLIB = os.path.join(HERE, "lib", "ProofLib.lean")

from formal.bridge_proof import PROGRAMS, generate_proof  # noqa: E402

# Two source `if`s in sequence: the nested-merge shape whose walk emits a
# chain of continuations (`seq2_cont_*`).  Generated here, not added to
# `PROGRAMS`, so the per-program pins keep their population.
SEQ2_SRC = ("def seq2(n):\n"
            "    x = 0\n"
            "    y = 0\n"
            "    if (n & 1) == 1:\n"
            "        x = 1\n"
            "    else:\n"
            "        x = 0\n"
            "    if (n & 2) == 2:\n"
            "        y = 1\n"
            "    else:\n"
            "        y = 0\n"
            "    return x + y\n")


def _read(path):
    with open(path) as f:
        return f.read()


def _bigbody_base(text):
    """The address the `bigbody` image is loaded at, as the proof states it.

    The base is the LINKED `__text` address (`formal/build.py`'s
    `_proof_code_slice` refuses to emit a proof whose base is not the linked
    one), so it moves whenever the link layout moves: it was 4294968256 when
    these pins were written and is 4294968960 since the proof began modelling
    the linked image (866cd5deb).  Pinning a literal therefore pins the link,
    not the emitter.  Read it from the proof instead, and require that the
    byte reader and the step lemma's instruction read agree on it.
    """
    m = re.search(r"def bigbody_code \(addr : Nat\) : UInt8 :=\n"
                  r"  if addr < (\d+) then 0\n", text)
    assert m, "the proof has no `bigbody_code` byte reader to read the base from"
    base = int(m.group(1))
    # `bigbody_insn_0` is the image's first word, so it is read AT the base;
    # every later decode lemma is at base + 4k.  If the reader states a base
    # other than the one the first word is read at, the reader and the lemmas
    # describe different images.
    assert f"theorem bigbody_insn_0 :\n  arm64_read_insn bigbody_code {base} = " in text, (
        "`bigbody_insn_0` is not read at the base the byte reader states, so "
        "the reader and the decode lemmas describe different images")
    return base


def _lean():
    from formal.lean import find_lean
    return find_lean(HERE)


def _generate(tmp, source, name, arch="arm64"):
    """Compile `source`, return `(proof_path, error)`; error is None on success.

    The generator is `formal.bridge_proof.generate_proof`, shared with the peak
    harness; this only turns a generator exception into a reported error.
    """
    try:
        return generate_proof(tmp, source, name, arch=arch), None
    except Exception as e:            # noqa: BLE001 -- the point is to report it
        return None, f"{type(e).__name__}: {e}"


def _bridge_tactic(text):
    """The tactic proving `eval_eq_mojo`, or None when there is no bridge.

    A typed function omits the whole section (the untyped `evalExpr` model does
    not match a fixed-width source model), so its absence is not a failure; all
    three programs here are untyped, so it is present for each."""
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        if ln.startswith("theorem eval_eq_mojo ("):
            out = []
            for follow in lines[i + 1:]:
                if not follow.strip():
                    break
                out.append(follow)
            return "\n".join(out)
    return None


def _theorem_block(text, name):
    """One theorem's text: from `theorem <name>`, up to the next top-level item.

    Used to assert what a `PASS` cannot: the file admits N `sorry` by the
    x86-64 model's design (<name>_compile_correct / <name>_compiles_correctly),
    so a whole-file `n == 0` would be the wrong gate — the gate is that those
    admissions never leak into the bridge being proven here."""
    m = re.search(
        rf"^theorem {re.escape(name)}[\s\S]*?"
        r"^(?=theorem |def |#eval |#check |$)",
        text, re.M)
    return m.group(0) if m else ""


def _declarations(text):
    """`[(name, text)]` for every line-start `theorem` the file declares, in
    order; each entry runs to the next declaration (or EOF)."""
    starts = [(m.start(), m.group(1))
              for m in re.finditer(r"^theorem (\S+)", text, re.M)]
    out = []
    for i, (pos, nm) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        out.append((nm, text[pos:end]))
    return out


def _lemmas(text, name):
    """`{theorem name: text}` for every `theorem {name}_*` the file declares.

    A generated proof is one declaration per line-start `theorem`; the next
    declaration (or EOF) ends the entry.  Used where a count of declarations —
    or what one declaration's statement says — is the property under test."""
    out = {}
    starts = [(m.start(), m.group(1))
              for m in re.finditer(r"^theorem (\S+)", text, re.M)]
    for i, (pos, thm) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        if thm.startswith(name + "_"):
            out[thm] = text[pos:end]
    return out


class TestBridgeSimpset(unittest.TestCase):
    """`sKey` has to be reachable from the bridge's simp set."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="bridge-simp-")
        cls.proofs, cls.errors = {}, {}
        for name, src in PROGRAMS.items():
            p, err = _generate(cls.tmp, src, name)
            cls.proofs[name], cls.errors[name] = p, err

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_program_generates_a_bridge(self):
        for name in PROGRAMS:
            with self.subTest(program=name):
                self.assertIsNone(self.errors[name],
                                  f"{name}: proof generation raised "
                                  f"{self.errors[name]}")

    def test_no_mem_frame_is_emitted_uncited(self):
        """A `{S}_mem_frame` is declared only if some other declaration cites it.

        The per-block frame lemma used to be declared for every net-zero block
        whether or not a carry used it: 22 uncited theorems on `bigbody`, which
        is what pushed the bridge proof to its byte ceiling.  A carry that needs
        a frame fact now cites a named lemma, so an unreferenced `_mem_frame`
        is dead weight and this pins that none is emitted.

        Also pinned here: `bigbody`'s generated text stays within its
        measured ceiling (1 181 450 bytes on current master, re-measured
        when the extended-register step lemmas for rows 95-103 landed
        after the replan -- 24a119ba0, merged in 7fffa8e1e; temp-worktree
        generation measured 1 144 416 bytes at the stack9 merge
        d5386e0b3 and 1 181 443 at 7fffa8e1e, with still no uncited
        `_mem_frame` emitted; re-measured at 95fcf54a0 (a20n475):
        1 181 450 bytes, the +7 over 20e03cdd3's 1 181 443 being seven
        one-byte hunks where linked-image offsets grew from three
        digits to four (360/368/376 -> 1400/1408/1416) as the linked
        image grew between 20e03cdd3 and 95fcf54a0 -- 28 replace hunks
        total, no declaration added or removed, still no uncited
        `_mem_frame`), and `ifonly`, `elif3` and `condassign` still
        generate.  Generation only; the Lean verdict is
        `TestTheNestedMergeWalkTypechecks`.
        """
        text = _read(self.proofs["bigbody"])
        frames = re.findall(r"^theorem (\w+)_mem_frame \(", text, re.M)
        for base in frames:
            with self.subTest(block=base):
                decl = _theorem_block(text, f"{base}_mem_frame")
                rest = text.replace(decl, "")
                self.assertIsNotNone(
                    re.search(rf"\b{base}_mem_frame\b", rest),
                    f"{base}_mem_frame is declared but no other declaration "
                    "cites it")
        size = len(text.encode())
        self.assertLessEqual(
            size, 1181450,
            f"bigbody generates {size} bytes, over the 1 181 450 ceiling")
        for name in ("ifonly", "elif3", "condassign"):
            with self.subTest(program=name):
                self.assertIsNone(self.errors[name])
                self.assertTrue(self.proofs[name],
                                f"{name} did not generate a proof")

    def test_the_ret_block_declares_a_window_frame_lemma(self):
        """The ret block declares ONE `{S}_ret_frame` window lemma.

        The ret block is not net-zero in `sp` (its `qT0` moves
        `sp := sp + 131072`, then each pair load is followed by `sp := +16`),
        so no per-block frame fact can state its frame.  What the ret block's
        frame carry needs is the window it actually reads: the exit `sp`
        at the block's own `sp` steps in order (the `131072` `qT0` move
        plus one `+16` per pair load -- five pairs in `bigbody`), and each
        of the ten words the pair loads read, at
        `st.sp + 131072 + {0, 8, ..., 72}` (x30 is the last, at +131144).
        The lemma is generic in the entry state, declared once beside the
        block's `_adv`/`_eq` -- before the `_cont_` chain that will cite
        it -- and stated in the exit expression.
        Generation only; the Lean verdict for the lemma text is
        `TestTheNestedMergeWalkTypechecks`.
        """
        text = _read(self.proofs["bigbody"])
        frames = re.findall(r"^theorem (\w+_ret_frame) \(st : Arm64State\)",
                            text, re.M)
        self.assertEqual(
            len(frames), 1,
            f"bigbody declares {len(frames)} `_ret_frame` lemmas "
            f"({frames}): the ret block must declare exactly one, "
            "generic in the entry state")
        body = _theorem_block(text, frames[0])
        self.assertIn(".sp = st.sp + 131072 + 16 + 16 + 16 + 16 + 16", body,
                      "the window lemma does not state the exit `sp` at "
                      "the block's own steps: 131072 (the `qT0` move) plus "
                      "five `+16` pair-load steps, as the block's words "
                      "give it (their sum, 131152, is the net shift)")
        self.assertIn("mem_read_u64", body,
                      "the window lemma states no memory read")
        for rel in range(0, 80, 8):
            with self.subTest(offset=rel):
                self.assertIn(f"st.sp + 131072 + {rel}", body,
                              f"the window lemma does not state the read "
                              f"at `st.sp + 131072 + {rel}`")
        self.assertLess(
            text.index(f"theorem {frames[0]}"),
            text.index("theorem bigbody_cont_"),
            "the window lemma is declared after the `_cont_` chain that "
            "cites it, so the citation cannot resolve")

    def test_every_cont_arm_declares_an_arm_frame_lemma(self):
        """Each cont arm that carries the x30 fact declares its own frame lemma.

        A nested-walk arm closes `have hfr : ({S_R}_qS{m_R - 1} (exit)).x30 =
        ({S_R}_qS{m_R - 1} st).x30` by citing its frame lemma.  Every such
        arm gets ONE `{S}_arm<k>_frame (st : Arm64State)`, declared before the
        `_cont_` theorem that holds the arm, generic in the entry state: its
        exit `sp` is the entry `sp`, each frame word the arm leaves alone
        reads as at entry, and the last conjunct IS the carried x30 fact (the
        epilogue's load over the arm's exit equals the load over `st`), in the
        goal's own projection form -- that conjunct is what part 2's carry
        cites.  The numbering is the text order, so the k-th `have hfr` (cont
        by cont, arm T before arm F) belongs to `_arm<k>`.

        This pin checks the correspondence and the declaration order; the
        citation itself is pinned by
        `test_the_frame_carries_are_named_not_inline_simps`.  Generation only.
        """
        proof, err = _generate(self.tmp, SEQ2_SRC, "seq2")
        self.assertIsNone(err, f"the seq2 fixture did not generate: {err}")
        fixtures = {"seq2": proof, "bigbody": self.proofs["bigbody"]}
        for name, path in fixtures.items():
            with self.subTest(program=name):
                text = _read(path)
                lemmas = _lemmas(text, name)
                order = list(lemmas)
                conts = [t for t in order
                         if re.fullmatch(rf"{name}_cont_\d+", t)]
                arms = sorted(
                    ((int(m.group(1)), t) for t in order
                     for m in [re.fullmatch(rf"{name}_b\d+_arm(\d+)_frame", t)]
                     if m),
                    key=lambda p: p[0])
                sites = []          # (cont theorem, its hfr count), text order
                for c in conts:
                    n = len(re.findall(r"^\s*have hfr : \(\w+_qS\d+ \(",
                                       lemmas[c], re.M))
                    sites.append((c, n))
                total = sum(n for _, n in sites)
                self.assertGreater(total, 0, f"{name}: no cont arm carries "
                                             "an `have hfr` fact")
                self.assertEqual(
                    [k for k, _ in arms], list(range(1, total + 1)),
                    f"{name}: {total} cont arms carry the x30 fact, but the "
                    f"arm frame lemmas are {[k for k, _ in arms]}")
                k = 0
                for c, n in sites:
                    for _ in range(n):
                        k += 1
                        arm = arms[k - 1][1]
                        with self.subTest(arm=arm):
                            self.assertLess(
                                order.index(arm), order.index(c),
                                f"{arm} is declared after {c}, which cites it")
                            body = lemmas[arm]
                            self.assertIn("(st : Arm64State)", body)
                            self.assertIn(".sp = st.sp", body)
                            self.assertEqual(body.count("mem_read_u64 ("), 2,
                                             "the frame lemma must state "
                                             "the two frame words")

    def test_the_ret_block_frame_carry_is_named(self):
        """The ret carry cites the chain's window lemma; no inline frame simp.

        `_ret_and_terminal` proves the ret block's x30 frame -- the return
        address read out of the epilogue's stack window -- against a guard
        chain that pushed its own frame below `st.sp`.  That proof used to be
        an inline `simp (disch := omega) [UInt64.toNat_sub, ...]` over every
        block def of the chain; it is now one `rw` per visited block of a
        declared `{S}_b{bi}_win_frame`, which states the cited window word at
        that block's exit state and at the entry state.  Generation only; the
        Lean verdict is `TestTheNestedMergeWalkTypechecks`.
        """
        proof, err = _generate(self.tmp, SEQ2_SRC, "seq2")
        self.assertIsNone(err, f"the seq2 fixture did not generate: {err}")
        text = _read(proof)
        ret = re.search(r"^theorem (seq2_b\d+)_ret_frame ", text, re.M)
        self.assertIsNotNone(ret, "seq2 declares no ret frame lemma, so the "
                                  "ret block cannot be named")
        bi = ret.group(1).split("_b")[1]
        lemmas = _lemmas(text, "seq2")
        carries = [n for n, t in lemmas.items()
                   if re.search(rf"^\s+have hfr_{bi} :", t, re.M)]
        self.assertEqual(
            len(carries), 1,
            f"the ret block's frame carry (`hfr_{bi}`) is not declared exactly "
            f"once ({carries}): it is the ret site this pins")
        cont = carries[0]
        self.assertRegex(cont, r"^seq2_cont_\d+$",
                         "the ret block's carry is not in a `_cont_` lemma")
        body = lemmas[cont]
        lines = body.split("\n")
        i = next(k for k, ln in enumerate(lines) if f"have hfr_{bi} " in ln)
        ind = len(lines[i]) - len(lines[i].lstrip())
        carry_lines = []
        for ln in lines[i + 1:]:
            if not ln.strip() or len(ln) - len(ln.lstrip()) <= ind:
                break
            carry_lines.append(ln)
        carry = "\n".join(carry_lines)
        self.assertNotIn(
            "simp (disch := omega) [UInt64.toNat_sub", carry,
            "the ret block's frame carry is still the inline frame simp: it "
            "must be a citation of the chain's window lemma")
        cited = [n for m in re.finditer(r"rw \[([^\]]*)\]", carry)
                 for n in re.findall(r"(\w+_win_frame)", m.group(1))]
        self.assertTrue(
            cited, f"the ret frame carry cites no `*_win_frame` lemma:\n{carry}")
        for lemma in cited:
            self.assertIn(f"theorem {lemma} ", text,
                          f"the carry cites `{lemma}`, which is not declared")
            self.assertLess(
                text.index(f"theorem {lemma} "), text.index(f"theorem {cont} "),
                f"`{lemma}` is declared after `{cont}`, which cites it")

    def test_the_chain_blocks_declare_win_frame_lemmas(self):
        """Each guard-chain block declares the ret window's cited word.

        The ret block's epilogue reads its return address out of a stack
        window far above `st.sp`; every guard-chain block between the merge
        entry and the ret must be shown to leave that word alone, or the
        carry cannot step over the chain.  Each chain block declares ONE
        `{S}_b{bi}_win_frame`, generic in the entry state, stating exactly
        one word: the exit state's `sp` on the left and the entry `sp` on the
        right, through the same `sp`-relative spelling (the defs' own chain,
        `st.sp + UInt64.ofNat ...`, not a summed numeral -- `rw` matches the
        spelling, not a normalised address).

        Only the cited word is stated: a window lemma for a word nothing
        reads is the uncited weight a `{S}_mem_frame` used to be, and this
        pins that the declared set IS the cited set.  The chain is the
        measured one -- seq2's b8, bigbody's b20, b24, b28, b32, b36 -- and
        the ret block (seq2 b12, bigbody b40) declares none.  Generation
        only.
        """
        chains = {"seq2": ["b8"],
                  "bigbody": ["b20", "b24", "b28", "b32", "b36"]}
        rets = {"seq2": "b12", "bigbody": "b40"}
        seq2, err = _generate(self.tmp, SEQ2_SRC, "seq2")
        self.assertIsNone(err, f"the seq2 fixture did not generate: {err}")
        fixtures = {"seq2": seq2, "bigbody": self.proofs["bigbody"]}
        for name, chain in chains.items():
            with self.subTest(program=name):
                text = _read(fixtures[name])
                lemmas = _lemmas(text, name)
                conts = [t for t in lemmas
                         if re.fullmatch(rf"{name}_cont_\d+", t)]
                cited = set()
                for c in conts:
                    for m in re.finditer(r"rw \[([^\]]*)\]", lemmas[c]):
                        cited |= {n for n in re.findall(
                            rf"({name}_b\d+_win_frame)", m.group(1))}
                declared = {t for t in lemmas if t.endswith("_win_frame")}
                self.assertEqual(
                    declared, cited,
                    f"{name}: declared window lemmas {sorted(declared)} are not "
                    f"the ones the `_cont_` chain cites {sorted(cited)}")
                self.assertEqual(
                    declared, {f"{name}_{b}_win_frame" for b in chain},
                    f"{name}: the guard chain's window lemmas are "
                    f"{sorted(declared)}, not the measured chain {chain}")
                self.assertNotIn(f"{name}_{rets[name]}_win_frame", text,
                                 "the ret block declares a window lemma: it is "
                                 "the window's reader, not a block that must "
                                 "leave it alone")
                for lemma in sorted(declared):
                    body = lemmas[lemma]
                    self.assertIn("(st : Arm64State)", body)
                    self.assertLess(
                        text.index(f"theorem {lemma} "),
                        text.index(f"theorem {name}_cont_"),
                        f"{lemma} is declared after the `_cont_` chain")
                    self.assertEqual(
                        body.count("mem_read_u64"), 2,
                        f"{lemma} states more than the one cited window word")
                    flat = " ".join(body.split())
                    head, sep, tail = flat.partition(
                        " = mem_read_u64 st.mem (st.sp")
                    self.assertTrue(
                        sep, f"{lemma} is not stated against the entry "
                             f"state's memory")
                    suffix = tail.split(").toNat", 1)[0]
                    self.assertTrue(
                        suffix == "" or suffix.startswith((" + ", " - ")),
                        f"{lemma}: the entry address `{suffix}` is not an "
                        f"`sp`-relative suffix")
                    self.assertIn(
                        f").sp{suffix}).toNat", head,
                        f"{lemma}: the exit address is not the same "
                        f"`sp` suffix as the entry address")

    def test_the_frame_carries_are_named_not_inline_simps(self):
        """The nested walk's frame carries cite a declared lemma; none inlines
        the frame simp.

        A frame carry is a `have hfr` (a cont arm's x30 fact) or `have
        hfr_<bi>` (the ret block's), in a `_cont_` declaration.  The inline
        `simp (disch := omega) [UInt64.toNat_sub, ...]` that proves it must not
        appear in any `*_cont_*` declaration or in the universal theorem: the
        frame fact is a declared lemma -- an `{S}_arm<k>_frame` for an arm
        carry, the ret block's `{S}_b<bi>_win_frame` window lemmas for the ret
        carry -- and each carry's proof must name one.  The lemma proofs that
        STATE the frame facts keep their simp -- they are not checked here.
        Generation only (seconds).
        """
        inline = "simp (disch := omega) [UInt64.toNat_sub, UInt64.toNat_add"
        carry = re.compile(r"^(\s*)have hfr(?:_\w+)? :")
        # The `seq2` fixture is the nested-walk class's own source.
        cases = {"seq2": TestTheNestedMergeWalkTypechecks.SRC,
                 "bigbody": PROGRAMS["bigbody"]}
        tmp = tempfile.mkdtemp(prefix="bridge-carry-")
        try:
            for name, src in cases.items():
                with self.subTest(program=name):
                    proof, err = _generate(tmp, src, name)
                    self.assertIsNone(err, f"{name}: generation raised {err}")
                    text = _read(proof)
                    declared = set(re.findall(
                        rf"^theorem ({re.escape(name)}_b\d+_(?:arm\d+_frame|"
                        rf"ret_frame|win_frame))\b", text, re.M))
                    self.assertTrue(
                        declared,
                        f"{name}: no declared frame lemma "
                        "(`_arm<k>_frame` / `_ret_frame`) to cite")
                    decls = _declarations(text)
                    checked = [(n, b) for n, b in decls
                               if "_cont_" in n
                               or n == f"{name}_compiles_correctly_universal"]
                    self.assertTrue(
                        any("_cont_" in n for n, _ in checked),
                        f"{name}: no `_cont_` declaration was emitted")
                    for dname, body in checked:
                        self.assertNotIn(
                            inline, body,
                            f"{name}: `{dname}` inlines a frame simp; the "
                            "frame carry must cite the named lemma")
                        lines = body.split("\n")
                        for i, line in enumerate(lines):
                            m = carry.match(line)
                            if not m:
                                continue
                            ind = len(m.group(1))
                            proof_lines = []
                            for nxt in lines[i + 1:]:
                                if nxt.strip() and \
                                        len(nxt) - len(nxt.lstrip()) <= ind:
                                    break
                                proof_lines.append(nxt)
                            cited = set(re.findall(r"\b\w+", "\n".join(
                                proof_lines))) & declared
                            self.assertTrue(
                                cited,
                                f"{name}: `{dname}` has a frame carry "
                                f"({line.strip()[:60]}) that cites no "
                                "declared frame lemma")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_guard_facts_cover_the_chain_that_set_the_flag(self):
        """A cont_K guard cites the carried values of every block that set
        the flag it tests, not only its own block's registers.

        `bigbody`'s guard chain (blocks 20/24/28/32/36) tests a flag an
        earlier block's run set: block 20's `adds` leaves the nzcv block
        24's cbz reads, over operands from merges 1 and 2.  Citing only
        the guard block's own registers rewrote `hv_3` at `hguard_24` and
        left `¬arm64_adds_flags (st.x20 + st.x21) (if …) …` -- a false
        decidable residual `native_decide` reports as a spurious
        counterexample, so the whole `bigbody` proof was refused at
        `-M 8192` (peak record rc=1).  Each guard's carried fact set is
        therefore cumulative along the chain: guard b<20+4k> carries
        facts 1..k+2.  The stack9 nested-walk form restates each carried
        `hv_k` as a bound lemma `hb_k : (st).x{19+k} ≤ 1` (proved by
        `rw [hv_k]`) before the `bv_decide` closer, in place of the
        original `try simp only [hv...]` citation; the cont_K terminal's
        peel-first shape is pinned in
        `TestMultiFactDeadGuardBounds`.  Generation only (seconds).
        """
        text = _read(self.proofs["bigbody"])
        expected = {20: [1, 2], 24: [1, 2, 3], 28: [1, 2, 3, 4],
                    32: [1, 2, 3, 4, 5], 36: [1, 2, 3, 4, 5, 6]}
        for bi, want in sorted(expected.items()):
            with self.subTest(guard=bi):
                start = text.index(f"have hguard_{bi} : ¬")
                arm = text[start:text.index(f"exact absurd hc_{bi}", start)]
                got = [(int(k), int(reg)) for k, reg in re.findall(
                    r"have hb_(\d+) : \(st\)\.x(\d+) ≤ 1 := by", arm)]
                self.assertEqual(
                    got, [(k, 19 + k) for k in want],
                    f"hguard_{bi} carries hb_{[k for k, _ in got]}; the "
                    f"flag it tests was set along the guard chain, whose "
                    f"carried values are hv_{want}")
                for k in want:
                    self.assertIn(
                        f"rw [hv_{k}]", arm,
                        f"hguard_{bi}'s hb_{k} does not cite hv_{k}")
                self.assertIn(
                    "try simp (disch := first | decide | omega) "
                    "[mem_read_after_write_u64", arm,
                    f"hguard_{bi}'s split branch does not close its mem "
                    "reads with the first/decide/omega discharger")
                self.assertIn(
                    "all_goals first | done | native_decide | "
                    "(try simp only [arm64_adds_flags, "
                    "arm64_subs_flags, arm64_matches_condition]; "
                    "bv_decide)", arm,
                    f"hguard_{bi} does not close with the multi-fact "
                    "bv_decide closer over its hb bounds")
        term = [l for l in text.split("\n") if "by_cases hc_s1" in l]
        self.assertTrue(term, "bigbody emitted no cont_K terminal")
        self.assertTrue(
            term[0].rstrip().endswith("<;> simp +decide [*]"),
            "the cont_K terminal's final case split does not close with "
            "`simp +decide [*]` after the peel-first terminal simp")

    def test_skey_is_in_the_bridge_simpset(self):
        for name, p in sorted(self.proofs.items()):
            if not p:
                continue
            with self.subTest(program=name):
                tac = _bridge_tactic(_read(p))
                self.assertIsNotNone(
                    tac, f"{name}: no `eval_eq_mojo` bridge was emitted")
                # The condition is split by `by_cases` and the goal is closed
                # by `simp`, so `sKey` must be in the SET (`simp_all [..]`) and
                # not merely somewhere in the tactic text.
                self.assertRegex(
                    tac, r"simp\w* \+decide \[[^\]]*\bsKey\b",
                    f"{name}: the bridge's simp set does not unfold `sKey`, so "
                    f"the `by_cases` hypothesis (the sign-flipped word order "
                    f"`_cmp_go` writes) and the goal's `if` (the `sKey l < sKey "
                    f"r` `evalExpr` writes) are two different terms and the "
                    f"bridge cannot close")

    def test_skey_is_what_evalexpr_compares_with(self):
        """The reason the simp entry exists, pinned on the library side.

        If `evalExpr` ever stops rendering a signed comparison through `sKey`,
        the simp entry above becomes a no-op and the ten examples go red
        again -- for a reason nothing here would report.  So assert the two
        facts the fix rests on, in the two files that carry them."""
        gen = _read(PROOF_GEN)
        self.assertIn("sKey", gen,
                      "the arm64 generator no longer mentions `sKey` at all")
        lib = _read(PROOFLIB)
        self.assertRegex(
            lib, r'def sKey \(x : UInt64\) : UInt64 :=',
            "`lib/ProofLib.lean` has no `sKey` definition; the bridge's simp "
            "entry would name an unknown constant and the file would not "
            "typecheck")
        n_signed = len(re.findall(
            r"=> if sKey \(evalExpr callFunc callFunc2 [lr] env\) [<>=≤≥]+ sKey",
            lib))
        self.assertGreater(
            n_signed, 0,
            "`evalExpr` no longer renders a comparison as `sKey l < sKey r`; "
            "the bridge's `sKey` entry has to be re-derived from whatever "
            "replaced it, not left as a token")

    def test_a_many_condition_bridge_is_split_once(self):
        """`bigbody`'s six argument-dependent conditions: ONE `simp_all`.

        A two-phase emission (`by_cases` over half the conditions, `simp_all`,
        then the rest) was measured WORSE on exactly this fixture: the
        mid-proof `simp_all` rewrites a goal whose `mojo`/`_go` are already
        unfolded but whose remaining `if` tests are still open, and the second
        pass over that term exhausts simp's step budget (`simp` failed:
        maximum number of steps exceeded, 4 goals).  The single split closes
        the bridge in one pass.  This is the Lean-free half of that
        measurement, so a re-introduced split is reported without a Lean run.
        """
        text = _read(self.proofs["bigbody"])
        tac = _bridge_tactic(text)
        self.assertIsNotNone(tac, "bigbody emitted no `eval_eq_mojo` bridge")
        self.assertEqual(
            tac.count("simp_all"), 1,
            f"the six-condition bridge has {tac.count('simp_all')} `simp_all` "
            f"passes, not one; the two-phase split leaves the second pass a "
            f"partially-unfolded goal and it exhausts simp's budget:\n{tac}")

    def test_step_lemma_facts_are_decided_and_decoded_not_recomputed(self):
        """Three kernel-memory charges removed from the emitted proof.

        Each is the same shape of waste: a fact the file already has, or a
        CLOSED word test, paid for again once per instruction/path.
          * `hinsn` is the `…_insn_{i}` theorem already declared by `rfl`;
            restating it with `native_decide` makes the kernel re-walk the
            whole code image once per step lemma.
          * a `_step_facts` discriminator is a closed `UInt32` test and is
            `decide`, not `native_decide` (one native compilation per fact,
            ~23 per branch instruction).
          * a `BL` past the code slice is a closed word read once the pc is
            rewritten out, so its `hinsn` is `rfl`, not `native_decide`; the
            CFG emitter writes one copy per PATH, so `bigbody`'s 64 paths
            asked the native compiler for the same decision 320 times.
        """
        text = _read(self.proofs["bigbody"])
        base = _bigbody_base(text)
        self.assertIn(
            f"arm64_read_insn bigbody_code {base} = (2847898621 : UInt32)"
            " := bigbody_insn_0", text,
            "`_sr_0` still re-derives its word with `native_decide` instead "
            "of reading the `bigbody_insn_0` lemma that states it")
        self.assertIn(
            "have hw : ((2847898621 : UInt32) &&& 0xffc00000) = 0xa9800000"
            " := by decide", text,
            "a closed `_step_facts` discriminator is still a "
            "`native_decide`, i.e. one native compilation per fact")
        self.assertNotRegex(
            text, r"rw \[hpc_\d+\]\n\s+native_decide",
            "a `BL` past the code slice still asks `native_decide` for a "
            "closed word read, once per CFG path")

    def test_the_decode_lemmas_stop_at_the_executable_region(self):
        """No `…_insn_{i}` for an interned string's words.

        `_exec_code_limit` is where the function bodies end and the interned
        strings begin.  A decode lemma for a data word is an `rfl` over the
        WHOLE code image, so on an image with 1 220 bytes of trap messages
        those lemmas are ~40 full kernel walks that no proof reads.  The step
        lemmas already stop there; the decode lemmas did not.

        The image is read back from `bigbody_code_blocks` (64-byte chunks,
        flattened here), not from a flat list: the flat spelling no longer
        exists in the arm64 lane, and the bytes between the two markers are
        the image and nothing else.
        """
        import formal.arm64_proof_gen as AP

        text = _read(self.proofs["bigbody"])
        self.assertIn(
            "def bigbody_code_blocks : List (List UInt8) :=\n", text,
            "the proof declares no `bigbody_code_blocks`")
        start = text.index("def bigbody_code_blocks")
        end = text.index("def bigbody_code (addr")
        listed = bytes(int(x, 16) for x in re.findall(
            r"0x([0-9a-fA-F]{2})", text[start:end]))
        # The emitted image is `code + [0xc0, 0x03, 0x5f, 0xd6]` (the RET
        # sentinel `_gen_code_defs` appends); `_exec_code_limit` is asked about
        # the code WITHOUT it, as every emitter does.
        self.assertEqual(listed[-4:], b"\xc0\x03\x5f\xd6",
                         "no appended RET sentinel in `bigbody_code_blocks`")
        # The image is whole instruction words plus the sentinel.  Its length
        # is not pinned: it is whatever the emitter produced, and the
        # assertions below are about where the executable region ends.
        self.assertEqual((len(listed) - 4) % 4, 0,
                         "the `bigbody` code image is not whole 32-bit words")
        code = listed[:-4]
        endlim = AP._exec_code_limit(code)
        self.assertLess(endlim, len(code),
                        "the fixture interns no string, so this asserts "
                        "nothing -- it needs a program whose image carries "
                        "the runtime's diagnostic messages")
        last = endlim // 4 - 1
        self.assertIn(f"theorem bigbody_insn_{last} ", text,
                      f"the decode lemmas stopped before the executable "
                      f"region's last word ({last})")
        self.assertNotIn(
            f"theorem bigbody_insn_{last + 1} ", text,
            "a decode lemma is declared for a word PAST `_exec_code_limit`, "
            "i.e. for an interned string's bytes; each is a full `getD` walk "
            "the proof never reads")

    def test_the_image_base_is_read_from_the_proof_and_must_agree(self):
        """The base the pins derive is the one the proof states, and a proof
        whose byte reader and step lemma disagree on it is refused.

        Pins used to be literals (4294968256), which moved when the proof
        began modelling the linked image; the derivation has to be real, or a
        drifted proof would pass the pins silently."""
        text = _read(self.proofs["bigbody"])
        self.assertEqual(_bigbody_base(text),
                         int(re.search(r"addr < (\d+) then 0", text).group(1)))
        base = _bigbody_base(text)
        drifted = text.replace(f"if addr < {base} then 0",
                               f"if addr < {base + 64} then 0", 1)
        with self.assertRaises(AssertionError,
                               msg="a base disagreement between the byte "
                                   "reader and the step lemma was accepted"):
            _bigbody_base(drifted)

    def test_the_code_image_is_read_per_block_not_walked_flat(self):
        """The byte reader is the two-level block read, not a flat-list walk.

        `arm64_step` reads the instruction word at every step of every CFG
        path, and the kernel pays for the read at every occurrence in the
        universal proof's terms.  The flat-list reader is one `List.getD`
        walk of the WHOLE 2 377-byte image per byte — measured on `bigbody`
        as the difference between its generated proof fitting the
        `-M 6144` budget and breaching it.  The block reader takes one `getD`
        per level (38 blocks of 64 bytes, last one short), so this pins the
        read shape itself rather than the image, which the previous row pins.
        The dylib lane keeps the flat list on purpose
        (`test_formal_call_proof_gen.py` pins `dylib_code_list`'s shape), so
        the assertion is on the arm64 `bigbody` reader.
        """
        text = _read(self.proofs["bigbody"])
        base = _bigbody_base(text)
        self.assertIn(
            "def bigbody_code (addr : Nat) : UInt8 :=\n"
            f"  if addr < {base} then 0\n"
            f"  else match bigbody_code_blocks.getD ((addr - {base}) / 64) [] with\n"
            f"    | c => c.getD ((addr - {base}) % 64) 0",
            text,
            "the byte reader is not the two-level block read: a flat-list "
            "`getD` is O(image) per read, and the universal proof reads one "
            "byte per step on every CFG path")
        self.assertNotIn(
            f"bigbody_code_list.getD (addr - {base}) 0", text,
            "the flat-list walk is back in the byte reader")

    def test_the_block_advance_applies_its_runs_certificate_once(self):
        """The per-block advance inhabits its `∃ s, runs … = some s` by the
        already-emitted `hcert`, not by a second application of the
        certificate.

        The old order proved the existential with `refine ⟨(state), ?_⟩;
        exact cert` and then re-emitted `hcert := cert`: the block's runs
        theorem instantiated at a nested run-exit state — whose kernel check
        is the advance's whole cost — applied twice per block (894
        applications on `bigbody`'s 64 paths).  The top-level site emits
        `hcert` first and inhabits the existential by it; this pins that the
        per-block site does too, and that each advance cites exactly the
        `hcert` it emitted.
        """
        text = _read(self.proofs["bigbody"])
        self.assertRegex(
            text,
            r"have hrun_ex_\d+ : ∃ s : Arm64State, [^\n]*= some s := ⟨\(",
            "the per-block advance no longer inhabits its run-exit "
            "existential by a term")
        self.assertNotRegex(
            text,
            r"have hrun_ex_\d+ : ∃ s : Arm64State, [^\n]*= some s := by",
            "the per-block advance re-derives its existential tactic-style "
            "(`refine ⟨…, ?_⟩; exact cert`), i.e. applies the block's runs "
            "certificate a second time")
        n_hcert = len(re.findall(
            r"have hcert_\d+ : arm64_runs bigbody_code \d+ ", text))
        n_adv = len(re.findall(
            r"have hrun_ex_\d+ : ∃ s : Arm64State, ", text))
        self.assertEqual(
            n_hcert, n_adv,
            f"{n_hcert} run-certificate `hcert`s for {n_adv} advances: a "
            f"certificate is emitted that no advance cites, or an advance "
            f"has no certificate to cite")

    def test_the_block_prefix_is_not_reproved_per_self(self):
        """Each `…_self{k}` cites its predecessor's facts by name, nothing more.

        `self{k}` is `arm64_runs … k = some (qS{k} st)`, and its proof is the
        prefix `self{k-1}` plus the ONE step `k-1`.  The earlier emission put
        every earlier step's `hpc`/`hs` fact inside `self{k}` (2k `have` lines
        for `self{k}`), so a block of length m re-elaborated about m^2 step
        facts.  Now every step is one named theorem (`<S>_hpc{k}`,
        `<S>_hs{k}`), each citing only its predecessor, and a self theorem
        cites exactly the pair for the step before it.
        """
        text = _read(self.proofs["bigbody"])
        n = 0
        for m in re.finditer(r"^theorem (\w+)_self(\d+) [\s\S]*?"
                             r"(?=^theorem |^def |\Z)", text, re.M):
            S, k, body = m.group(1), int(m.group(2)), m.group(0)
            n += 1
            with self.subTest(theorem=f"{S}_self{k}"):
                inline = re.findall(r"^  have (?:hs|hpc)\d+ ", body, re.M)
                self.assertLessEqual(
                    len(inline), 2,
                    f"`{S}_self{k}` carries {len(inline)} step facts inline: "
                    f"the prefix is being re-proved, not cited by name")
                prev = k - 1
                # Step 0 needs only its `hs`; every later step's `self` also
                # cites the `hpc` its step's pc side condition reads.
                cites = [f"have hs{prev} := {S}_hs{prev} st hpc"]
                if prev > 0:
                    cites.insert(0, f"have hpc{prev} := {S}_hpc{prev} st hpc")
                for c in cites:
                    self.assertIn(c, body,
                                  f"`{S}_self{k}` does not cite its "
                                  f"predecessor's fact by name: `{c}`")
                    fact = c.split(" := ")[1].split()[0]
                    self.assertIsNotNone(
                        re.search(rf"^theorem {re.escape(fact)} ", text, re.M),
                        f"`{fact}` is cited but never stated as a theorem")
        self.assertGreater(n, 0, "no `…_self{k}` theorems generated")

    def test_the_block_advance_and_identity_are_declared_per_block(self):
        """The block's advance and identity are DECLARED once, not per visit.

        A visit to a block used to inline the block's advance — `rec1_glue_gen`
        applied to the block's own `_runs`/`_mid` certificates, plus the
        `hexit` `simp` discharging the exit-avoidance premise — and re-derive
        the visit's run identity with `injection hrun.symm.trans hcert`.  Both
        are facts about the BLOCK, generic in its entry state (`_runs` is
        generic in `st`, `_mid` in `st` and the exit address), so each is now
        declared once beside the certificate as `{name}_bN_adv` /
        `{name}_bN_eq` and the visit cites it.

        Measured on `bigbody` (64 leaves): 894 inline `rec1_glue_gen`
        applications and 901 inline `injection`s before; 30 and 0 after — one
        application per certified block, none in the walk.  This is the
        advance half of the compositional walk the enclosing doc asks for: the
        lemma a chain over the block sequence composes is exactly `_adv`, so
        the property pinned here (one advance per block, none inline) is what
        that chain starts from rather than the whole of it.
        """
        text = _read(self.proofs["bigbody"])
        lemmas = _lemmas(text, "bigbody")
        n_runs = sum(1 for k in lemmas
                     if re.fullmatch(r"bigbody_b\d+_runs", k))
        advs = {k: v for k, v in lemmas.items()
                if re.fullmatch(r"bigbody_b\d+_adv", k)}
        eqs = {k: v for k, v in lemmas.items()
               if re.fullmatch(r"bigbody_b\d+_eq", k)}
        self.assertGreater(n_runs, 1, "bigbody declares no block certificates")
        self.assertEqual(len(advs), n_runs,
                         f"{len(advs)} `_adv` lemmas for {n_runs} block "
                         f"certificates: the advance is not one per block")
        self.assertEqual(len(eqs), n_runs,
                         f"{len(eqs)} `_eq` lemmas for {n_runs} block "
                         f"certificates")
        # Generic in the entry state, with the `m + g` fuel split a chain
        # composes on: `g` is the fuel the caller still has (and which it
        # spends itself), `m` the straight-line run this block executes.
        for name, block in sorted(advs.items()):
            with self.subTest(lemma=name):
                self.assertIn("(st : Arm64State) (g : Nat) (hpc : st.pc = ",
                              block,
                              "an `_adv` lemma is not generic in the entry "
                              "state and the remaining fuel")
                self.assertRegex(
                    block,
                    r"arm64_go_exit st bigbody_code \d+ \(\d+ \+ g\) =",
                    "an `_adv` lemma does not state the `(m + g)` fuel split "
                    "the chain composes")
        for name, block in sorted(eqs.items()):
            with self.subTest(lemma=name):
                self.assertIn("(st : Arm64State) (s' : Arm64State) "
                              "(hpc : st.pc = ", block,
                              "an `_eq` lemma is not generic in the entry and "
                              "run-exit states")
        # One `rec1_glue_gen` application per block, and the body derives
        # neither the advance nor the identity again.
        self.assertEqual(
            len(re.findall(r"^\s+exact rec1_glue_gen ", text, re.M)), n_runs,
            "a `rec1_glue_gen` application is declared that is not the one "
            "`_adv` per block")
        body = text[text.index("theorem bigbody_compiles_correctly_universal"):]
        self.assertEqual(
            body.count("rec1_glue_gen"), 0,
            "the universal body still applies `rec1_glue_gen` inline: the "
            "block's `_adv` lemma is what a visit cites")
        self.assertEqual(
            len(re.findall(r"bigbody_b\d+_mid\b", body)), 0,
            "the universal body still cites a block's `_mid` exit-avoidance "
            "certificate inline; that application is inside `_adv` now")
        self.assertEqual(
            body.count("injection"), 0,
            "the universal body still re-derives a run identity by "
            "`injection`; the block's `_eq` lemma is that fact")
        # The walk's advances: in the NESTED shape the advances are
        # distributed across the continuation chain (emitted before the
        # theorem) and the theorem body, so the citations are counted over
        # both -- the per-block `_adv` declarations sit before the cont
        # lemmas, so this slice holds citations only.
        _c0 = text.find("theorem bigbody_cont_")
        walk = text[_c0:] if _c0 != -1 else body
        self.assertGreaterEqual(
            len(re.findall(r"bigbody_b\d+_adv\b", walk)), n_runs,
            "the walk cites fewer advances than there are blocks")
        # A RET block's advance cannot be unconditional: whether `x30` holds
        # the address that jumps out is a fact about the ENTRY state, which
        # only the path knows, so it is a premise and the visit passes its
        # own.  `ifonly` has two such blocks (one per `return`).
        ret = _read(self.proofs["ifonly"])
        self.assertRegex(
            ret,
            r"(?m)^theorem ifonly_b\d+_adv \(st : Arm64State\) \(g : Nat\)"
            r" \(hpc : st\.pc = \d+\)\n    \(hjump : ",
            "a RET block's advance does not take the jump side condition as "
            "a premise")
        self.assertRegex(
            ret,
            r"ifonly_b\d+_adv [^\n]* hpc_\d+ hjump_\d+",
            "a visit does not pass the RET block's `hjump` to its advance")

    def test_the_state_summaries_are_declared_per_block_for_x0(self):
        """One `{S}_sum_x0` per certified block that writes x0, and nothing else.

        The compositional walk (part2 step 1, landed 2026-12-08) composes the
        value flow from per-block facts, not from the path's re-spelled chain.
        The fact it needs is the block's x0 effect: `arm64_reg 0 (exit state)
        = <the last writer of x0, over the block's own defs>`.  It is generic
        in the entry state, proved from the block's own `_qS/_qT` defs -- no
        path, no `hsid` chain -- so the walk can cite it as a constant-size
        fact instead of re-unfolding the path.

        Three pins, all text: (i) one theorem per certified block that writes
        x0 (derived from the defs text, not from the walk's own accounting);
        (ii) the theorem mentions no `_exit`/`hsid_` -- the RHS is the block's
        own last-writer expression; (iii) the statement is generic in `st` --
        no concrete state literal, no `Arm64State.init`.

        The walk does NOT cite these yet: the DFS still re-emits the value
        flow per leaf, so they are preparatory declarations (step 4 is what
        wires them in).  This pins the shape that step 4 composes.
        """
        text = _read(self.proofs["bigbody"])
        lemmas = _lemmas(text, "bigbody")
        # The blocks with a runs certificate, and the x0-writing spellings
        # `_step_rhs` emits (a `arm64_set_reg 0` application, including the
        # record-update form a pair load produces).
        n_runs = sum(1 for k in lemmas
                     if re.fullmatch(r"bigbody_b\d+_runs", k))
        self.assertGreater(n_runs, 1, "bigbody declares no block certificates")
        x0_blocks = set()
        for m in re.finditer(
                r"def bigbody_b(\d+)_qT\d+ \(st : Arm64State\) : Arm64State "
                r"(?::=|->)\n(.*?)\n(?=def |theorem |/--|$)",
                text, re.S):
            bi, body = int(m.group(1)), m.group(2)
            if "arm64_set_reg 0 " in body or "x0 :=" in body:
                x0_blocks.add(bi)
        sums = {k: v for k, v in lemmas.items()
                if re.fullmatch(r"bigbody_b\d+_sum_x0", k)}
        sum_blocks = {int(re.fullmatch(r"bigbody_b(\d+)_sum_x0", k).group(1))
                      for k in sums}
        self.assertEqual(
            sum_blocks, x0_blocks,
            "the `_sum_x0` theorems are not one per certified block that "
            "writes x0: missing " + str(sorted(x0_blocks - sum_blocks))
            + ", unexpected " + str(sorted(sum_blocks - x0_blocks)))
        self.assertGreater(len(sums), 0, "bigbody emits no `_sum_x0` at all")
        # One per block, no duplicates.
        self.assertEqual(len(sums), len(sum_blocks),
                         "duplicate `_sum_x0` theorems for one block")
        for name, block in sorted(sums.items()):
            with self.subTest(lemma=name):
                self.assertRegex(
                    block,
                    r"theorem bigbody_b\d+_sum_x0 \(st : Arm64State\)"
                    r" \(hpc : st\.pc = \d+\) :",
                    "the summary is not generic in the entry state: it does "
                    "not bind `st` as a free variable with the entry pc fact")
                self.assertNotRegex(
                    block, r"Arm64State\.init",
                    "the summary's statement specialises the entry state")
                self.assertNotRegex(
                    block, r"_exit\b|hsid_",
                    "the summary's RHS mentions `_exit` or an `hsid_` fact: "
                    "the RHS is the block's own last-writer expression over "
                    "the block's own defs, never the path")
                self.assertRegex(
                    block, r"arm64_reg 0 \(",
                    "the summary does not state an `arm64_reg 0` read of the "
                    "exit state")

    def test_the_branch_facts_are_declared_per_block_where_the_block_decides_them(self):
        """One `{S}_cond` per source branch whose own block decides it.

        Part2 step 2 (landed 2026-12-08): the
        per-visit `hcond_<bi>` is about the path's state and is closed per path
        by `rw [hsid_<bi>]`.  When the branch's own run writes the flags (a
        `B.cond` after a `cmp`) or the tested register (a `CBZ`/`CBNZ` on a
        CSET of the block), the fact is about the block's exit state over the
        entry state `st`, with one entry hypothesis per source variable.

        Pins: (i) the blocks that get a fact are exactly the ones the fixtures'
        decide-locally rule names (ifonly: block 2; elif3: blocks 2, 4, 6);
        (ii) each fact is generic -- `st` is a free binder with the entry pc,
        the statement has no `Arm64State.init`, the proof has no `hsid_` or
        `_exit`; (iii) every entry hypothesis is an `st.x<R> = <v>` fact the
        proof uses; (iv) the fact's source condition is the SAME text as the
        per-visit `hcond_<bi>` it replaces, so the generic fact states the
        condition the walk assumes and not a different one.
        """
        def facts(text, name):
            return {int(m.group(1)): m for m in re.finditer(
                rf"theorem {name}_b(\d+)_cond \(st : Arm64State\) "
                r"\(hpc : st\.pc = \d+\)"
                r"((?: \(\w+ : UInt64\) \(hx_\w+ : st\.x\d+ = \w+\))*) :\n"
                r"    \((.*)\) ↔ ¬\((.*)\) := by\n((?:  .*\n)+)", text)}

        expect = {"ifonly": {2}, "elif3": {2, 4, 6}}
        for name, blocks in sorted(expect.items()):
            with self.subTest(program=name):
                text = _read(self.proofs[name])
                got = facts(text, name)
                self.assertEqual(
                    set(got), blocks,
                    f"{name}: the branch facts are not on the blocks that "
                    f"decide their own condition")
                for bi, m in sorted(got.items()):
                    binders, stmt_src, proof = m.group(2), m.group(4), m.group(5)
                    with self.subTest(block=bi):
                        self.assertNotIn(
                            "Arm64State.init", m.group(0).split(":= by")[0],
                            "the fact's statement specialises the entry state")
                        self.assertNotRegex(
                            proof, r"hsid_|_exit\b",
                            "the fact's proof unfolds a path (`hsid_`/`_exit`)")
                        for hx in re.findall(r"\(hx_(\w+) : st\.x\d+ = \w+\)",
                                             binders):
                            self.assertIn(
                                f"hx_{hx}", proof,
                                f"entry hypothesis hx_{hx} is never used")
                        perv = re.findall(
                            rf"have hcond_{bi} : .*? ↔ ¬\((.*)\) := by", text)
                        self.assertTrue(
                            perv, f"block {bi} has no per-visit `hcond_{bi}`")
                        for src in set(perv):
                            self.assertEqual(
                                src, stmt_src,
                                f"block {bi}: the generic fact's source "
                                f"condition differs from the per-visit hcond")

    def test_the_frame_facts_are_declared_per_block_for_the_condition_registers(self):
        """One `{S}_frame_x{R}` per block that leaves a condition register alone.

        Part2 step 2, rest (landed 2026-12-08):
        a condition's hypothesis `hx_<v> : st.x<R> = <v>` is about a later
        block's entry state, so the walk must carry `x<R>` across every block
        in between.  The carrying fact is the frame: a block whose own run does
        not write `x<R>` leaves it as it found it.  A block that writes it gets
        no frame; its value is the block's own last-writer expression.

        Pins: (i) the blocks that get a frame for x19 (the register the
        fixtures' `n` lives in) are exactly the ones whose emitted run leaves
        x19 alone -- ifonly {2} (block 0 writes x19), elif3 {2, 4, 6},
        condassign {2, 3}; (ii) each frame is generic -- `st` is a free binder
        with the entry pc, the statement has no `Arm64State.init`, the proof
        has no `hsid_` or `_exit`, and the RHS reads `st` directly.
        """
        frame_re = re.compile(
            r"theorem (\w+)_b(\d+)_frame_x(\d+) \(st : Arm64State\) "
            r"\(hpc : st\.pc = \d+\) :\n"
            r"    arm64_reg (\d+) \((.*)\) = arm64_reg (\d+) st := by\n"
            r"((?:  .*\n)+)")
        expect = {"ifonly": {2}, "elif3": {2, 4, 6}, "condassign": {2, 3}}
        for name, blocks in sorted(expect.items()):
            with self.subTest(program=name):
                text = _read(self.proofs[name])
                lemmas = _lemmas(text, name)
                frames = {}
                for key, body in lemmas.items():
                    m = re.fullmatch(rf"{name}_b(\d+)_frame_x19", key)
                    if m:
                        frames[int(m.group(1))] = body
                self.assertEqual(
                    set(frames), blocks,
                    f"{name}: the x19 frame facts are not on the blocks that "
                    f"leave x19 alone")
                for bi, body in sorted(frames.items()):
                    with self.subTest(block=bi):
                        m = frame_re.search(body)
                        self.assertIsNotNone(
                            m, "the frame's statement is not the generic "
                            "`arm64_reg R (exit st) = arm64_reg R st` shape")
                        self.assertEqual(m.group(4), "19")
                        self.assertEqual(m.group(6), "19")
                        self.assertNotIn(
                            "Arm64State.init", body.split(":= by")[0],
                            "the frame's statement specialises the entry state")
                        self.assertNotRegex(
                            m.group(7), r"hsid_|_exit\b",
                            "the frame's proof unfolds a path")

    def test_the_branch_facts_are_cited_at_the_visit_not_reclosed_per_path(self):
        """A visit to a block that decides its own branch CITES `{S}_cond`.

        Step 2's fact (`test_the_branch_facts_are_declared_per_block_…`) was
        emitted beside the certificate but nothing cited it: every visit --
        one per CFG path through the block -- re-closed the same condition
        with the per-path closer (`rw [hsid_<bi>]`, the block's whole def
        chain plus the `hprior_*` facts, the spill peel, the flag rewrite
        and `bv_decide`).  That closer is a property of the BLOCK, so the
        visit now rewrites with `hsid_<bi>` (its own run identity, still
        per visit) and applies the generic fact at its entry state, passing
        the entry register facts the walk already proved (`hprior_<pb>_<v>`
        for the block its entry state is built from).

        Pins: for every block with a generic fact, EVERY `hcond_<bi>` in
        the universal body is that two-line citation -- it names
        `{name}_b{bi}_cond (` and carries none of the closer's hallmarks
        (the `try rw [arm64_flag_…]` step or the `simp [h, …] <;> bv_decide`
        line).  Shapes the fact does not cover (short-circuit chains,
        range-loop heads, a branch decided by a prior block) keep the
        per-path closer and are not asserted here.
        """
        def hcond_bodies(text, bi):
            lines = text.splitlines()
            out = []
            for i, line in enumerate(lines):
                if f"have hcond_{bi} :" in line:
                    indent = len(line) - len(line.lstrip())
                    body = []
                    for nxt in lines[i + 1:]:
                        if nxt.strip() and \
                                (len(nxt) - len(nxt.lstrip())) <= indent:
                            break
                        body.append(nxt)
                    out.append("\n".join(body))
            return out

        expect = {"ifonly": {2}, "elif3": {2, 4, 6}, "condassign": {2}}
        for name, blocks in sorted(expect.items()):
            with self.subTest(program=name):
                text = _read(self.proofs[name])
                for bi in sorted(blocks):
                    with self.subTest(block=bi):
                        bodies = hcond_bodies(text, bi)
                        self.assertTrue(
                            bodies, f"block {bi} has no per-visit hcond")
                        for body in bodies:
                            self.assertIn(
                                f"exact {name}_b{bi}_cond (", body,
                                f"hcond_{bi} is not closed by citing the "
                                f"generic fact: {body[:200]}")
                            self.assertNotIn(
                                "try rw [arm64_flag_", body,
                                f"hcond_{bi} still carries the per-path "
                                f"closer's flag rewrite")
                            self.assertNotIn(
                                "simp [h,", body,
                                f"hcond_{bi} still carries the per-path "
                                f"closer's closing simp")

    def test_the_shared_continuation_lemma_carries_the_block_below_the_merge(
            self):
        """The merge's continuation below it is declared ONCE and cited twice.

        Step 4's first increment (doc: FORMAL_eval_eq_mojo_bridge_red_on_head-
        part2, "Status 2026-12-09 (round 11)"): for the one-merge
        terminal-at-merge shape, everything below the branch -- the return
        block's advance, the hit and the terminal value flow -- is emitted as
        ONE top-level lemma `{name}_cont_1`, generic in the merge entry state
        `st` and taking the arm-proved facts (`hpc`, `hx30`, `hres`) as
        hypotheses.  Each arm of the split proves those three over its own
        state and `exact`s the lemma, so the block below the merge is
        ADVANCED once (`have h_adv_4` count 1, was 2) however many CFG paths
        reach it.

        Pins, all red on the pre-increment generator (no `_cont_1`
        declaration, `h_adv_4` twice, no citations): the lemma exists with
        the generic shape; the advance below the merge occurs exactly once;
        both arms cite the lemma; the terminal is carried inside the lemma
        (`exact hres`), not re-emitted per arm.  The other fixtures keep the
        DFS byte-for-byte -- the planner refuses their shapes -- so they
        declare no `_cont_1`.
        """
        text = _read(self.proofs["condassign"])
        thms = _lemmas(text, "condassign_cont")
        self.assertIn("condassign_cont_1", thms,
                      "no shared continuation lemma was declared")
        stmt = thms["condassign_cont_1"]
        header = stmt.split(":= by", 1)[0]
        self.assertIn("(st : Arm64State)", header,
                      "the continuation is not generic in the entry state")
        self.assertIn("(f : Nat)", header,
                      "the continuation is not generic in the fuel")
        for hyp in ("(hpc : st.pc = ", "(hx30 : (condassign_b4_qS4 st).x30",
                    "(hres : ((condassign_b4_qT4 st)).x0 = mojo n"):
            self.assertIn(hyp, header,
                          f"the continuation lacks the hypothesis {hyp!r}")
        self.assertIn("| some s => s.x0 = mojo n", header,
                      "the continuation's conclusion is not the terminal "
                      "proposition")
        body = stmt.split(":= by", 1)[1]
        self.assertIn("have h_adv_4 ", body,
                      "the return block's advance is not inside the lemma")
        self.assertIn("arm64_go_exit_hit", body,
                      "the hit is not inside the lemma")
        self.assertIn("exact hres", body,
                      "the lemma does not close from the hres hypothesis")
        self.assertEqual(text.count("have h_adv_4 "), 1,
                         "the block below the merge is advanced more than "
                         "once in the file")
        self.assertEqual(
            text.count("exact condassign_cont_1 n "), 2,
            "the merge's two arms do not both cite the shared continuation")
        # The arms still prove the three hypotheses over their OWN states:
        # the per-arm cost moved, it did not disappear.
        self.assertIn("have hx30_c : (condassign_b4_qS4 (s_3)).x30", text)
        self.assertIn("have hres_c : ((condassign_b4_qT4 (s_3))).x0", text)
        # The shapes the planner refuses keep the DFS: no lemma declared.
        # (`bigbody` is NOT here any more: the nested-merge walk covers it
        # -- its own pin is
        # `test_the_nested_merge_walk_shares_one_continuation_chain`.)
        for name in ("ifonly", "elif3"):
            with self.subTest(program=name):
                other = _read(self.proofs[name])
                self.assertNotIn("_cont_1", other,
                                 f"{name}: the walk engaged on a shape the "
                                 f"planner refuses")

    def test_a_branch_arm_that_ends_in_b_shares_the_continuation(self):
        """An `else` arm that ends in an unconditional `b` joins the walk.

        `if n > 0: x = 1 / else: x = 0` compiles so that the fall arm is a
        `b`-kind block (its edge is the `b` to the merge), not a `seq` chain.
        The planner refused every `b` arm, so this shape kept the per-path DFS
        and the block below the merge was advanced once per arm.  Now the arm
        walks its `b` edge (the same `_emit_b_edge` the entry path uses) and
        the merge's continuation is ONE lemma, cited by both arms.

        Red on the pre-change planner: no `_cont_1` and `have h_adv_5 ` twice.
        The fixture is generated here rather than added to `PROGRAMS`, so the
        per-program pins above keep their population.
        """
        src = ("def ifelse_b_arm(n):\n"
               "    if n > 0:\n"
               "        x = 1\n"
               "    else:\n"
               "        x = 0\n"
               "    return x\n")
        proof, err = _generate(self.tmp, src, "ifelse_b_arm")
        self.assertIsNone(err, f"the fixture did not generate: {err}")
        text = _read(proof)
        thms = _lemmas(text, "ifelse_b_arm_cont")
        self.assertIn("ifelse_b_arm_cont_1", thms,
                      "the `b`-armed merge did not plan the shared walk")
        stmt = thms["ifelse_b_arm_cont_1"]
        self.assertIn("(hx30 : (ifelse_b_arm_b5_qS4 st).x30", stmt.split(":= by", 1)[0],
                      "the continuation is not stated over the return block")
        self.assertEqual(text.count("have h_adv_5 "), 1,
                         "the block below the merge is advanced once per arm")
        self.assertEqual(text.count("exact ifelse_b_arm_cont_1 n "), 2,
                         "the merge's two arms do not both cite the lemma")
        # The `b` arm's own edge is emitted inside its arm, once.
        self.assertEqual(text.count("have hs_3 : arm64_step"), 1,
                         "the `b` arm's edge is not emitted in its arm")
        # Each arm establishes the merge's pc over its own state; after a
        # `b` edge that is by construction, not by a run fact.
        self.assertEqual(text.count("have hpc_c : "), 2)

    def test_the_nested_merge_walk_shares_one_continuation_chain(self):
        """Two source `if`s in sequence: ONE chain of continuations, each
        block advanced once per merge, not once per CFG path.

        `seq2` is the nested-merge shape the terminal-at-merge increment
        refused (its last merge converges at the stack-floor guard chain,
        and the first merge's continuation contains the next branch): the
        DFS emitted 2^2 leaves with the whole continuation below each merge
        re-emitted per leaf.  The walk emits `{name}_cont_2` (the guard
        chain + ret + the ONE terminal) and `{name}_cont_1` (the split at
        the second branch), deepest-first, each generic in the merge entry
        state and carrying the branch-selected register values as
        `hv_k : arm64_reg R_k st = (if src_k then vT_k else vF_k)`
        hypotheses.

        Red on the pre-change planner: no `_cont_1`/`_cont_2`, and
        `have h_adv_5 ` twice (the two leaves below the first branch).
        The fixture is generated here rather than added to `PROGRAMS`, so
        the per-program pins above keep their population.
        """
        src = SEQ2_SRC
        proof, err = _generate(self.tmp, src, "seq2")
        self.assertIsNone(err, f"the fixture did not generate: {err}")
        text = _read(proof)
        thms = _lemmas(text, "seq2_cont")
        self.assertIn("seq2_cont_2", thms,
                      "the nested shape did not plan the shared walk")
        self.assertIn("seq2_cont_1", thms,
                      "the nested shape did not plan the shared walk")
        # deepest-first: cont_2 (the guard chain + ret) precedes cont_1,
        # so every citation resolves
        self.assertLess(text.index("theorem seq2_cont_2"),
                        text.index("theorem seq2_cont_1"),
                        "the continuation chain is not emitted deepest-first")
        # the carried branch-selected values: cont_2 carries BOTH
        # registers' if-forms, cont_1 only the first's (the second is
        # written below it)
        stmt2 = thms["seq2_cont_2"].split(":= by", 1)[0]
        self.assertIn("(hv_1 : (st).x20 = (if ((n &&& 1) = 1) then "
                      "UInt64.ofNat 1 else UInt64.ofNat 0))", stmt2)
        self.assertIn("(hv_2 : (st).x21 = (if ((n &&& 2) = 2) then "
                      "UInt64.ofNat 1 else UInt64.ofNat 0))", stmt2)
        stmt1 = thms["seq2_cont_1"].split(":= by", 1)[0]
        self.assertIn("(hv_1 : (st).x20", stmt1)
        self.assertNotIn("hv_2", stmt1,
                         "cont_1 carries a value written below its split")
        # the parameter fact is a hypothesis of the citing levels only
        self.assertIn("(hx_19 : st.x19 = n)", stmt1)
        self.assertNotIn("hx_19", stmt2,
                         "cont_K carries a parameter fact nothing cites")
        # every per-visit fact exactly once (the Done-when property)
        for stem in ("hcond", "h_adv"):
            counts = {}
            for m in re.finditer(rf"have {stem}_(\d+) ", text):
                bi = int(m.group(1))
                counts[bi] = counts.get(bi, 0) + 1
            self.assertTrue(counts, f"no `{stem}_*` facts")
            for bi, n in sorted(counts.items()):
                self.assertEqual(
                    n, 1,
                    f"`{stem}_{bi}` is emitted {n} times, once per CFG path "
                    f"through block {bi}")
        # both arms of the first branch cite cont_1; both arms of cont_1
        # cite cont_2
        self.assertEqual(text.count("exact seq2_cont_1 n "), 2)
        self.assertEqual(text.count("exact seq2_cont_2 n "), 2)
        # the terminal value flow is emitted ONCE (inside cont_2): the
        # model's nested ifs decided case by case, not per leaf
        self.assertEqual(
            text.count("by_cases hc_s1 : ((n &&& 1) = 1) <;> by_cases "
                       "hc_s2 : ((n &&& 2) = 2)"), 1)
        # the guard's taken arm is a DEAD edge (no run reaches its trap), so
        # it closes by absurdity inside cont_2, the negated condition proved
        # from the block's own run.  It must NOT close with the trap closure:
        # that closure is valid only under a `none => True` statement, and
        # `seq2` states `none => False`.
        self.assertIn("theorem seq2_cont_2", text)
        cont2_body = thms["seq2_cont_2"].split(":= by", 1)[1]
        self.assertEqual(cont2_body.count("exact True.intro"), 0,
                         "a dead trap arm closed with the trap closure")
        self.assertEqual(
            len(re.findall(r"exact absurd hc_(\d+) hguard_\1\b", cont2_body)),
            1, "the guard's dead taken arm does not close once by absurdity")

    # The walk rewrite landed (doc: FORMAL_eval_eq_mojo_bridge_red_on_head-
    # part2): the compositional walk emits each block's `hcond_{bi}` /
    # `h_adv_{bi}` once per merge, not once per CFG path -- measured on
    # `bigbody` (six conditions, previously 1/2/4/8/16/32 copies of
    # `hcond`), every count is now 1.  The `expectedFailure` marker is off;
    # the kernel witness for the nested mechanism is the two-sequential-if
    # fixture in `TestTheNestedMergeWalkTypechecks`, and `bigbody`'s own
    # Lean check is the integrator's heavy run (it breaches the light lane's
    # 8 GB ceiling).
    def test_the_universal_proof_walks_blocks_once_not_per_leaf(self):
        """Each block's per-visit facts are emitted ONCE in the universal proof.

        The DFS emits a block's `have hcond_{bi} :` and `have h_adv_{bi} :`
        once for every CFG path that reaches it, so a program with K
        conditions in sequence grows as 2^K declarations.  The walk the doc
        asks for is one chain over the block sequence, so each block's
        condition closure and advance appear exactly once, whatever the
        number of paths.  Asserted for every fixture; the fixture that
        fails today is `bigbody` (K = 6).

        The doc's clause (b), that the chain is built from
        `go_exit_cbz_taken`/`go_exit_cbz_fall`, is not asserted here: those
        lemmas are not in the library yet (the library has `go_exit_step`,
        `go_exit_cons`, `go_exit_within`), so there is no name to pin.
        """
        def per_block(text, stem):
            counts = {}
            for m in re.finditer(rf"have {stem}_(\d+) ", text):
                bi = int(m.group(1))
                counts[bi] = counts.get(bi, 0) + 1
            return counts

        for name in sorted(PROGRAMS):
            with self.subTest(program=name):
                text = _read(self.proofs[name])
                for stem in ("hcond", "h_adv"):
                    counts = per_block(text, stem)
                    self.assertTrue(counts, f"{name}: no `{stem}_*` facts")
                    for bi, n in sorted(counts.items()):
                        self.assertEqual(
                            n, 1,
                            f"{name}: `{stem}_{bi}` is emitted {n} times, "
                            f"once per CFG path through block {bi}")

    def test_the_walk_has_one_planner_the_disabled_wp_walk_is_gone(self):
        """The compositional walk has ONE planner: the live `_plan_*_walk` chain.

        The disabled `_gen_wp_walk` (its threshold `_WP_MIN_PATHS = 10 ** 9`
        was unreachable, so it never ran) and every helper that existed only
        for it are retired, together with its `wp-walk-terminal` CFG leaf.
        Pinned two ways: the retired names are absent from the generator
        module, and the shape the live chain owns still generates (`bigbody`'s
        `_cont_` chain), so the removal did not take the walk with it."""
        import formal.arm64_proof_gen as pg
        retired = ["_gen_wp_walk", "_WP_MIN_PATHS", "_wp_cond_text",
                   "_via_prog_default", "_WP_MEM_LEMMAS", "_ARM64_STATE_FIELDS"]
        still_there = [n for n in retired if hasattr(pg, n)]
        self.assertEqual(
            still_there, [],
            f"the disabled compositional walk's names are still defined in "
            f"formal/arm64_proof_gen.py: {still_there}")
        self.assertNotIn(
            "wp-walk-terminal", _read(PROOF_GEN),
            "the `wp-walk-terminal` CFG leaf is still emitted or registered "
            "in the generator, though its planner is gone")
        text = _read(self.proofs["bigbody"])
        self.assertIn(
            "bigbody_cont_", text,
            "`bigbody` no longer declares its `_cont_` chain: the live walk "
            "planner did not survive the removal")


class TestBridgeTypechecks(unittest.TestCase):
    """The bridge must actually close, with no hole left behind."""

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the typecheck. "
                "Run `make prooflib` (or `python3 tools/suite.py prooflib`) "
                "first -- every assertion below is about Lean accepting the "
                "generated bridge, and none of it runs without it.")
        from formal.lean import check_proof_cached
        cls.tmp = tempfile.mkdtemp(prefix="bridge-lean-")
        cls.results = {}
        for name, src in PROGRAMS.items():
            p, err = _generate(cls.tmp, src, name)
            if err:
                cls.results[name] = (False, err, 0)
            else:
                ok, detail, _cached, n = check_proof_cached(
                    p, repo_root=HERE)
                cls.results[name] = (ok, detail, n)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_bridge_typechecks_with_no_sorries(self):
        for name, (ok, detail, n) in sorted(self.results.items()):
            with self.subTest(program=name):
                self.assertTrue(ok, f"{name}: {detail}")
                self.assertEqual(n, 0, f"{name}: the proof admits {n} `sorry`")


class TestABranchArmThatIsAnUnconditionalBranchTypechecks(unittest.TestCase):
    """The `b`-armed walk's Lean verdict, fresh: the kernel accepts the shared
    continuation when one arm reaches the merge by an unconditional `b`.

    Its own class, not a `PROGRAMS` entry: the fixture is one more Lean run
    (about 16 s, 2 GB) that only this shape needs, and the per-program pins
    above iterate `PROGRAMS` and should not pay for it.
    """

    SRC = ("def ifelse(n):\n"
           "    if n > 0:\n"
           "        x = 1\n"
           "    else:\n"
           "        x = 0\n"
           "    return x\n")

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the typecheck. "
                "Run `make prooflib` (or `python3 tools/suite.py prooflib`) "
                "first.")
        from formal.lean import check_proof_cached
        cls.tmp = tempfile.mkdtemp(prefix="bridge-barm-")
        p, err = _generate(cls.tmp, cls.SRC, "ifelse_b_arm")
        cls.err = err
        cls.result = None
        if p is not None:
            cls.result = check_proof_cached(p, repo_root=HERE)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_shared_continuation_typechecks_with_no_sorries(self):
        self.assertIsNone(self.err, f"the fixture did not generate: {self.err}")
        ok, detail, _cached, n = self.result
        self.assertTrue(ok, f"Lean rejected the `b`-armed walk: {detail}")
        self.assertEqual(n, 0, f"the proof admits {n} `sorry`")


class TestTheNestedMergeWalkTypechecks(unittest.TestCase):
    """The nested walk's kernel verdict, fresh: the chain of continuations
    typechecks with no sorries.

    Two source `if`s in sequence -- the shape whose first merge's
    continuation contains the next branch, and whose last merge converges at
    the stack-floor guard chain.  The walk emits `{name}_cont_2` (the guard
    chain + ret + the ONE terminal) and `{name}_cont_1` (the split at the
    second branch), each carrying the branch-selected register values as
    if-form hypotheses; this is the kernel witness that the carried facts,
    the frame steps and the terminal's case split actually close.

    Its own class, not a `PROGRAMS` entry: the fixture is one more Lean run
    that only this shape needs, and the per-program pins above iterate
    `PROGRAMS` and should not pay for it.
    """

    SRC = SEQ2_SRC

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the typecheck. "
                "Run `make prooflib` (or `python3 tools/suite.py prooflib`) "
                "first.")
        from formal.lean import check_proof_cached
        cls.tmp = tempfile.mkdtemp(prefix="bridge-nested-")
        p, err = _generate(cls.tmp, cls.SRC, "seq2")
        cls.err = err
        cls.proof = p
        cls.result = None
        if p is not None:
            cls.result = check_proof_cached(p, repo_root=HERE)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_continuation_chain_typechecks_with_no_sorries(self):
        self.assertIsNone(self.err, f"the fixture did not generate: {self.err}")
        ok, detail, _cached, n = self.result
        self.assertTrue(ok, f"Lean rejected the nested-merge walk: {detail}")
        self.assertEqual(n, 0, f"the proof admits {n} `sorry`")

    def test_the_dead_guard_arm_closes_on_the_path_facts(self):
        """The dead stack-floor guard's closer restates each carried `hv_k`
        the guard's flag depends on as a bound lemma `hb_k`, unfolds the
        flag to bitvector form and closes with `bv_decide` over those
        bounds -- no case split on the `if`s (two facts here, four leaves;
        the shape does not scale to `bigbody`'s six) and no bare
        `native_decide` over the free entry state, which refuses it
        (`Expected type must not contain free variables`): that refusal is
        the failure the Lean check above would report.  A text pin, so the
        regression shows without the Lean run."""
        self.assertIsNone(self.err, f"the fixture did not generate: {self.err}")
        text = _read(self.proof)
        start = text.index("have hguard_8 : ¬")
        arm = text[start:text.index("exact absurd hc_8", start)]
        self.assertIn("have hb_1 : (st).x20 ≤ 1 := by", arm)
        self.assertIn("rw [hv_1]; split <;> simp", arm)
        self.assertIn("have hb_2 : (st).x21 ≤ 1 := by", arm)
        self.assertIn("rw [hv_2]; split <;> simp", arm)
        self.assertIn("try simp only [arm64_adds_flags, arm64_subs_flags, "
                      "arm64_matches_condition]; bv_decide", arm)
        self.assertNotIn("(repeat' split)", arm)
        self.assertNotIn("all_goals native_decide", arm)


class TestMultiFactDeadGuardBounds(unittest.TestCase):
    """`bigbody`'s multi-fact dead guards carry per-fact bound lemmas.

    Text only -- no Lean in this class: `bigbody`'s own typecheck is the
    heavyweight `TestBridgeTypechecks` run, and what this pins is the
    emitted shape that run depends on.  Guard 36's flag is computed from
    the running sum spilled and reloaded through blocks 20/24/28/32, so
    its arm must carry a bound for EVERY carried fact on the path
    (`hb_1..hb_6`), each before the closer, and -- with six facts -- no
    `(repeat' split)` closer: that is 2^6 leaves whose proof terms the
    kernel rejects.  The `facts=()` dead FALL arms (the DFS/terminal
    walk's `_emit_dead_arm` callers) are untouched by the bounds shape:
    `condassign`'s guard arm still closes with the bare
    `all_goals native_decide` and carries no `hb_` at all.
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="bridge-multifact-")
        cls.texts = {}
        for name in ("bigbody", "condassign"):
            p, err = _generate(cls.tmp, PROGRAMS[name], name)
            if err is not None:
                raise AssertionError(f"{name} did not generate: {err}")
            cls.texts[name] = _read(p)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def _guard_arm(self, text, bi):
        start = text.index(f"have hguard_{bi} : ¬")
        return text[start:text.index(f"exact absurd hc_{bi}", start)]

    def test_guard_36_carries_a_bound_per_path_fact_before_the_closer(self):
        arm = self._guard_arm(self.texts["bigbody"], 36)
        closer = arm.index("all_goals first | done | native_decide")
        for k, reg in ((1, 20), (2, 21), (3, 22), (4, 23), (5, 24), (6, 25)):
            bound = f"have hb_{k} : (st).x{reg} ≤ 1 := by"
            self.assertIn(bound, arm)
            self.assertLess(arm.index(bound), closer,
                            f"hb_{k} is not emitted before the closer")
        self.assertIn("bv_decide", arm[closer:])

    def test_multi_fact_guards_do_not_split(self):
        text = self.texts["bigbody"]
        for bi in (24, 28, 32, 36):
            arm = self._guard_arm(text, bi)
            self.assertNotIn("(repeat' split)", arm,
                             f"guard {bi} still splits on its facts")

    def test_the_terminal_peels_memory_before_the_sp_fold(self):
        """`bigbody`'s terminal first simp carries no `u64_sub_add` fold:
        the fold rewrites each guard block boundary's `sp` arithmetic into
        a different syntactic address form, so the ret epilogue's reads no
        longer match the guard blocks' writes and the memory peel cannot
        fire (64 unsolved `mem_read_u64` goals).  The peel -- with the
        guard arms' `first | decide | omega` discharger, since `decide`
        alone cannot prove the `(sp-16)+8` wrap -- runs on the
        block-written forms first, and the value simp set is applied only
        after it.  A text pin; the Lean verdict is the full-file check."""
        text = self.texts["bigbody"]
        term = text[text.index("-- terminal value flow"):]
        term = term[:term.index("by_cases hc_s1")]
        first = term[term.index("simp +decide only"):]
        first = first[:first.index("\n")]
        self.assertNotIn("u64_sub_add", first)
        self.assertNotIn("u64_sub_sub", first)
        peel = term.index("all_goals try simp (disch := first | decide | omega)")
        self.assertLess(term.index("simp +decide only"), peel)
        vsp = term.index("try simp only [", peel)
        self.assertIn("u64_sub_add", term[vsp:term.index("\n", vsp)])

    def test_the_facts_empty_fall_arm_is_unchanged(self):
        text = self.texts["condassign"]
        start = text.index("have hguard_0 :")
        arm = text[start:text.index("exact absurd hguard_0 hc_0", start)]
        self.assertIn("try simp (disch := first | decide | omega)", arm)
        self.assertIn("\n      all_goals native_decide\n", arm)
        self.assertNotIn("hb_", arm)


# One program per side of `_eval_eq_conds_tactic`'s split.  `constcond` is a
# body whose every condition is a closed constant proposition — under the
# historical emission it was split by `by_cases` like everything else, so its
# cost was 2^k `simp_all` passes for k decisions that `native_decide` could
# settle outright, and the 40-program A/B on the fuzz corpus (27/13 passes
# before, 30/10 after, three programs repaired, none regressed) is exactly
# this class flipping.  `condconst` mixes one argument-dependent condition
# with one closed constant, so it must keep exactly ONE `by_cases` and carry
# the other as a decided fact.
CONDITION_FACT_PROGRAMS = {
    # `0 - 7 ≠ 0 - 12` is a constant under u64 wrap-around — the p28 shape in
    # which an untyped `have` was inferred as `Nat` (`0 - 7 = 0` saturates),
    # so `native_decide` refuted it and the whole proof died.  Pinned through
    # the `(N : UInt64)` cast in the have proposition.
    "constcond": "def constcond(n):\n"
                 "    x = 0\n"
                 "    if (0 - 7) != (0 - 12):\n"
                 "        x = 1\n"
                 "    return x\n",
    "condconst": "def condconst(n):\n"
                 "    x = 0\n"
                 "    if (n & 0xFF) > 5:\n"
                 "        x = 1\n"
                 "    if (0 - 7) != (0 - 12):\n"
                 "        x = 2\n"
                 "    return x\n",
}


class TestBridgeClosedConditionFacts(unittest.TestCase):
    """Closed constant conditions are `have`-decided, not split by `by_cases`.

    The historical tactic ran `by_cases h{i} : <cond>` for EVERY condition and
    let `simp_all` close each leaf, so a program whose `if` tests are all
    constants paid 2^k `simp_all` passes to decide k things that
    `native_decide` settles in one go — and the all-constant programmes were
    the ones furthest past the maxSteps ceiling.  `_eval_eq_conds_tactic` now
    emits each closed constant condition as `have h{i} : (… ) := (by
    native_decide)` and reserves `by_cases` for the conditions that genuinely
    depend on an argument.  The A/B on 2026-10-11 (same 40 sources, both
    emissions): 27/13 pass/fail before, 30/10 after, three programs repaired
    and none regressed.  This class pins the emission SHAPE (the mechanism
    the A/B measured) and, on x86-64, that the resulting proof really closes.

    The `(N : UInt64)` cast is not cosmetic: an isolated `have h : (0 - 7 ≠
    0 - 12) := by native_decide` infers `Nat` for the subtraction, whose
    saturated `0 - 7 = 0` makes the proposition a different one and refutes
    it.  The x86-64 arch is used for the typecheck because the ARM64 step
    certificates carry an unrelated `mem_read_u64`-after-`mem_write_u64`
    rewrite gap for these exact bodies (present on the old emission too); the
    arm64 generator's tactic text is still asserted.
    """

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the typecheck. "
                "Run `make prooflib` (or `python3 tools/suite.py prooflib`) "
                "first -- every assertion below is about Lean accepting the "
                "generated bridge, and none of it runs without it.")
        from formal.lean import check_proof_cached
        cls.tmp = tempfile.mkdtemp(prefix="bridge-condfacts-")
        cls.tactics, cls.results, cls.proofs = {}, {}, {}
        for name, src in CONDITION_FACT_PROGRAMS.items():
            p, err = _generate(cls.tmp, src, name, arch="x86_64")
            if err:
                cls.results[name] = (False, err, 0)
                continue
            cls.proofs[name] = _read(p)
            cls.tactics[name] = _bridge_tactic(cls.proofs[name]) or ""
            ok, detail, _cached, n = check_proof_cached(p, repo_root=HERE)
            cls.results[name] = (ok, detail, n)
        cls.arm64 = {
            name: _bridge_tactic(_read(pp)) or ""
            for name, src in CONDITION_FACT_PROGRAMS.items()
            for pp, err in [_generate(cls.tmp, src, name + "_a", arch="arm64")]
            if not err
        }

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_condition_fact_proof_typechecks(self):
        for name, (ok, detail, n) in sorted(self.results.items()):
            with self.subTest(program=name):
                self.assertTrue(ok, f"{name}: {detail}")
                block = _theorem_block(self.proofs[name], "eval_eq_mojo")
                self.assertIn("theorem eval_eq_mojo (", block,
                              f"{name}: no `eval_eq_mojo` theorem in the "
                              f"generated proof")
                self.assertNotIn(
                    "sorry", block,
                    f"{name}: the eval_eq_mojo theorem itself admits a "
                    f"`sorry`.  The file's {n} sorries are the x86-64 model's "
                    f"idealization theorems (<name>_compile_correct, "
                    f"<name>_compiles_correctly) admitted by design for every "
                    f"proof, and they must not leak into the bridge")
                self.assertLessEqual(
                    n, 2,
                    f"{name}: {n} `sorry`-admitting declarations; beyond the "
                    f"two model-idealization theorems, something new is "
                    f"admitted")

    def test_closed_conditions_are_have_decided(self):
        for name, tac in sorted(self.tactics.items()):
            with self.subTest(program=name):
                self.assertIn("(by native_decide)", tac,
                              f"{name}: no closed condition is emitted as a "
                              f"`have … := (by native_decide)` fact")
                self.assertRegex(
                    tac, r"have h\d+ : .*\(\(0 : UInt64\)\)",
                    f"{name}: the have proposition does not pin its numerals "
                    f"to UInt64, so Lean infers `Nat` for a `0 - 7`-shaped "
                    f"operand and the decided fact is a different proposition")

    def test_by_cases_is_reserved_for_parameter_conditions(self):
        const, mixed = self.tactics["constcond"], self.tactics["condconst"]
        self.assertNotIn("by_cases", const,
                         "an all-constant-program still splits by_cases; it "
                         "pays the 2^k leaf cost the decided facts exist to "
                         "remove")
        self.assertRegex(mixed, r"by_cases h0 :", "the parameter condition "
                         "was not split")
        self.assertLessEqual(mixed.count("by_cases"), 2,
                             "more than the one open condition is split — a "
                             "closed constant is being treated as open")

    def test_no_duplicate_hypotheses_in_the_simp_sets(self):
        """Regression pin for the arm64 call site double-listing `hs`."""
        for name, tac in sorted(self.tactics.items()):
            with self.subTest(program=name):
                self.assertNotRegex(
                    tac, r"\[[^\]]*h0, h0",
                    f"{name}: `h0` appears twice in the simp set")
        for name, tac in sorted(self.arm64.items()):
            with self.subTest(program=name, arch="arm64"):
                self.assertNotRegex(
                    tac, r"\[[^\]]*h0, h0",
                    f"{name}: `h0` appears twice in the ARM64 simp set")


class TestTheBridgeBindsEveryParameter(unittest.TestCase):
    """`MojoFunc.mk` carries the source's parameter NAMES, and all of them.

    `MojoFunc.mk` took ONE name and `evalFunc`'s environment answered 0 for
    every other name, so a two-parameter function's AST was a function whose
    second parameter was silently 0 — the bridge could not say what a
    two-parameter model was even if the rest of the apparatus could apply one.
    Both halves now carry a list, and this pins the emitted VALUE rather than
    the mechanism: the generated `ast` names every parameter of the source.

    It also pins what is still refused, because the two are the same fact seen
    from both sides: `_go_apply` refuses a model whose arity disagrees with the
    theorem it is the model of. A test that only checked the list would let
    someone widen one half and leave the other reading `binders[0]`.
    """

    def test_the_ast_value_names_every_parameter(self):
        """`_param_list_lean` — the ONE reader both generators use."""
        import formal.arm64_proof_gen as AP

        class _P:
            def __init__(self, *names):
                self.params = [(n, None) for n in names]

        self.assertEqual(AP._param_list_lean(_P("n")), '["n"]')
        self.assertEqual(AP._param_list_lean(_P("n", "m")), '["n", "m"]')
        self.assertEqual(AP._param_list_lean(_P("a", "b", "c")),
                         '["a", "b", "c"]')
        self.assertEqual(AP._param_list_lean(_P()), "[]")

    def test_the_generated_ast_carries_a_name_list_and_the_sites_pass_one(self):
        """The emitted TEXT of a one-parameter proof, which is what a reader of
        a generated file sees.

        `MojoFunc.mk "ifonly" "n"` became `MojoFunc.mk "ifonly" ["n"]`, and every
        `evalFunc`/`evalFuncF` site now passes the argument LIST. Both are
        invisible in a `PASS` — a proof that mentions an unknown constructor or
        passes a `UInt64` where a `List` is expected does not elaborate, which
        is a build failure the census reports as one, so this is a cheap text
        check for the class of change that a `native_decide` cannot catch.
        """
        tmp = tempfile.mkdtemp(prefix="bridge-params-")
        try:
            src = "def oneparam(n):\n    if n > 0:\n        return 1\n    return 0\n"
            p, err = _generate(tmp, src, "oneparam")
            self.assertIsNone(err, err)
            text = _read(p)
            ast = [ln for ln in text.split("\n") if ln.startswith("def ast :")]
            self.assertEqual(len(ast), 1,
                             f"expected exactly one `def ast`, got {ast}")
            self.assertIn('MojoFunc.mk "oneparam" ["n"]', ast[0],
                          "the AST does not carry the parameter NAME as a list")
            # The two statement shapes that carry the argument, spelled out
            # rather than pattern-matched across lines: the universal theorem's
            # `n` and one of the numbered `eval_eq_mojo_<v>` tests. The two
            # handlers (`callFunc` for unary and `callFunc2` for two-argument
            # calls) sit between `evalFunc ast` and the argument and wrap over
            # three lines, so a line-oriented check would be checking the wrong
            # line; the argument list and the literal `callFunc2` are pinned
            # together because "the list is passed" and "the arity-2 handler is
            # passed" are the same call now.
            for want in ("[n] ((fun name arg0 arg1 => 0)) = mojo n",
                         "[(UInt64.ofNat 0)] ((fun name arg0 arg1 => 0))"
                         " = mojo (UInt64.ofNat 0)"):
                self.assertIn(want, text,
                              f"no `{want}` in the proof: an `evalFunc` site "
                              f"still passes a bare argument where the bridge "
                              f"now takes the model's argument LIST")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_two_parameter_model_is_applied_at_its_arity(self):
        """`_go_apply` at the model's arity, and a MISMATCH refused by name.

        It used to read `binders[0]` and apply ONE argument, which for
        `def f(a, b): return a + b` produced `def mojo (n : UInt64) := f_go n` —
        an argument-count error Lean does not recover from. The apparatus that
        made the correct application impossible (`mojo` declared
        `UInt64 -> UInt64`, one `n` in every theorem, `test_input` a single
        integer) is at the entry's arity now, so the correct application is the
        ordinary one.

        What is left to refuse is the case this is actually good at: a model
        whose arity disagrees with the theorem it is the model of, which is a
        GENERATOR bug rather than a program shape.
        """
        import formal.arm64_proof_gen as AP
        defs = ("def twoparam_go (a : UInt64) (b : UInt64) : UInt64 :=\n"
                "  a + b\n")
        self.assertEqual(AP._go_apply(defs, "twoparam", ["n", "n1"]),
                         "twoparam_go n n1")
        with self.assertRaises(NotImplementedError) as cm:
            AP._go_apply(defs, "twoparam")        # one argument, two binders
        msg = str(cm.exception)
        for needle in ("twoparam_go", "2 argument(s)", "1", "n"):
            self.assertIn(needle, msg,
                          f"the refusal must name BOTH counts, because a model "
                          f"and the theorem it is the model of disagreeing "
                          f"about the arity is what it exists to report; got "
                          f"{msg!r}")

    def test_prooflib_binds_by_position_and_leaves_an_unbound_name_at_zero(self):
        """The two library lemmas, named — the bridge's contract in one line each.

        They are `simp` on `MojoEnv`, so this asserts they EXIST rather than
        proving them: a rename would break the generated proofs' simp sets and
        this would name the new name instead of the old one.
        """
        lib = _read(PROOFLIB)
        self.assertRegex(lib, r"theorem mojoEnv_binds_by_position",
                         "lib/ProofLib.lean no longer states that the i-th name "
                         "binds the i-th value")
        self.assertRegex(lib, r"theorem mojoEnv_unbound_name_is_zero",
                         "lib/ProofLib.lean no longer states that a name no "
                         "argument answers for is 0")
        self.assertRegex(
            lib, r"\| mk \(name : String\) \(params : List String\)",
            "`MojoFunc.mk` does not carry a parameter-NAME list, so the AST "
            "cannot say what a two-parameter function takes")


# `~` is BITWISE and `not` is LOGICAL, and one spelling for both was a MODEL
# bug rather than a codegen one: the generator rendered `~x` as
# `if x = 0 then 1 else 0`, which is `not`, so every program using `~` had a
# source model that is a model of a different program.  Nothing caught it
# because both sides of the bridge made the SAME mistake -- `evalExpr` evaluated
# `unop "not"` the same way -- so `eval_eq_mojo` agreed, about a program nobody
# ran.  The bug that measured this was filed as
# FORMAL_the_semantic_model_renders_a_bitwise_not_as_a_logical_one and is FIXED,
# so its doc is deleted per CLAUDE.md and the commit that landed this is the
# record.  The fix carries four sites (three in the generator, one in
# `lib/ProofLib.lean`) and has to carry all four, because a fix that lifted only
# the `_go` halves would make `eval_eq_mojo` FALSE for every program using `~`.
#
# The machine half turned out to need a fifth change, which that bug's "what is
# NOT the cause" asserted was not needed ("`~` lowers to ORN/NOT, and both are
# in the step tables"): `arm64_step`'s ORN arm matched `0x0A200000`, which is ORN
# (IMMEDIATE), while the codegen emits ORN (SHIFTED REGISTER) at `0xAA200000`
# as `MVN`'s alias -- so the word `~x` lowers to fell through every arm, and
# proof generation for ANY program containing `~` was refused with "CFG
# decomposition unsupported for this function shape".  The arm's body had the
# two source operands the wrong way round as well (`NOT Rn OR Rm` rather than
# `Rn OR NOT Rm`), which no emitted word had ever reached.  Both are pinned
# below, from the encoder's own bytes.
BITNOT_PROGRAM = "def main(n):\n    return ~n\n"
# The doc's own reproducer, one function and no call: the `& ~31` align idiom
# this repository uses in three places, which is where the wrong model was
# found.
BITNOT_ALIGN_PROGRAM = "def main(n):\n    return (n + 48) & ~31\n"


def _typed_model(source, root_name):
    """The `_go` text a TYPED function produces (fixed-width `vtypes`).

    `generate_arm64_proof` is what asks the typed question, through
    `types.uses_typed_model`; this asks the same two tables directly so the
    typed half can be read without compiling anything.
    """
    import formal.arm64_proof_gen as G
    from formal.build import parse_module
    from formal.type_vocab import (DEFAULT_INT_TYPE, function_var_types,
                              parse_type_name, resolve)
    from types import SimpleNamespace
    import fire_compiler as F

    fns = [f for f in parse_module(source) if isinstance(f, F.FunctionDef)]
    call_types = {g.name: resolve(parse_type_name(g.return_type) or DEFAULT_INT_TYPE)
                  for g in fns}
    root = next((f for f in fns if f.name == root_name), fns[-1])
    tc = {"typed": True, "vtypes": function_var_types(root, call_types),
          "call_types": call_types}
    prog = SimpleNamespace(functions=fns, externs=[])
    return "\n\n".join(G._go_defs_for(prog, root, tc))


def _models(source, root_name):
    """The UNtyped `_go` text, which is the other of the two model paths."""
    from test_formal_call_proof_gen import _models as untyped
    return untyped(source, root_name)


class TestBitwiseNotIsNotLogicalNot(unittest.TestCase):
    """The SOURCE half: the model of `~x`, and the AST that has to agree with it.

    Each row is one of the four sites, and they are four separate readers of one
    decision -- so the test is four rows rather than one, because a fix that
    lifted three of them leaves a model that is wrong in a way no single
    assertion can name.
    """

    def test_the_untyped_model_complements_every_bit(self):
        got = _models(BITNOT_PROGRAM, "main")
        self.assertIn("n ^^^ 0xFFFFFFFFFFFFFFFF", got,
                      f"the model of `~n` is not a bitwise complement:\n{got}")
        self.assertNotIn("if n = 0 then", got,
                         f"the model of `~n` is a LOGICAL not:\n{got}")

    def test_a_typed_complement_is_taken_at_the_declared_width(self):
        """32-bit `~x` is `t32s (x ^^^ 0xffffffff)`, not a 64-bit complement.

        The width matters and it is not a detail: a 32-bit `~x` that were
        modelled at 64 bits would agree with the machine only after the mask
        commuted with the truncator, which is one coincidence rather than one
        rule, and the machine's own lowering is "complement 64 bits, then
        `_emit_trunc` to the operand's declared type".
        """
        got = _typed_model("def f(n: Int32):\n    return ~n\n", "f")
        self.assertIn("t32s ((t32s n) ^^^ 0xffffffff)", got,
                      f"a 32-bit `~n` is not complemented at its own width:\n{got}")
        got16 = _typed_model("def f(n: UInt16):\n    return ~n\n", "f")
        self.assertIn("t16u ((t16u n) ^^^ 0xffff)", got16,
                      f"a 16-bit `~n` is not complemented at its own width:\n{got16}")

    def test_the_ast_names_bnot_and_leaves_not_logical(self):
        """`~` and `not` get different OPERATOR NAMES, so `evalExpr` can differ.

        Overloading one spelling for both is what made the bridge agree with a
        wrong model: both sides computed `not` for a program whose machine
        answer is MVN/NOT.
        """
        import formal.arm64_proof_gen as G
        from formal.build import parse_module
        import fire_compiler as F

        fns = [f for f in parse_module("def f(n):\n    return ~n\ndef g(n):\n"
                                       "    return not n\n")
               if isinstance(f, F.FunctionDef)]
        self.assertEqual(G._expr_ast(fns[0].body[0].value),
                         '(MojoExpr.unop "bnot" (MojoExpr.var "n"))')
        # The logical one keeps its name, because every condition in the corpus
        # spells it and `evalExpr`'s `"not"` arm is `if x = 0 then 1 else 0`.
        self.assertEqual(G._expr_ast(fns[1].body[0].value),
                         '(MojoExpr.unop "not" (MojoExpr.var "n"))')

    def test_eval_expr_renders_bnot_as_a_complement(self):
        """The LIBRARY half, in both places that have to know about it.

        `evalExpr`'s evaluation and the `evalExpr_unop` lemma are two
        statements of the same function, and the lemma is what
        `evalFunc_eq_mojo_all` is built from -- so a `bnot` arm added to one and
        not the other makes the library not typecheck, which is the cheap
        failure, rather than prove something false, which is not.
        """
        lib = _read(PROOFLIB)
        self.assertRegex(
            lib,
            r'\| MojoExpr\.unop "bnot" operand => evalExpr callFunc callFunc2 '
            r'operand env \^\^\^ \(0xFFFFFFFFFFFFFFFF : UInt64\)',
            "`evalExpr` does not evaluate `unop \"bnot\"` as a bitwise "
            "complement; it falls through to the identity arm and the model's "
            "`~n` is `n`")
        self.assertRegex(
            lib, r'\| "bnot" => evalExpr callFunc callFunc2 operand env \^\^\^ '
                r'\(0xFFFFFFFFFFFFFFFF : UInt64\)',
            "`evalExpr_unop` does not state `bnot` either, so the congruence "
            "and `evalFunc_eq_mojo_all` chain describes a different function "
            "than `evalExpr` defines")

    def test_the_orn_the_codegen_emits_is_the_orn_the_model_matches(self):
        """The machine half, from the encoder's own bytes.

        Asked of the words `formal/arm64.py` actually produces rather than of a
        literal, because the two disagreed once already: the model matched
        `0x0A200000` (ORN immediate) and the codegen emits `0xAA200000` (ORN
        shifted register), so an `~x` was an unmodelled word and
        `_step_branch_index` answered `None` for it. The second half of the
        assertion is the OPERAND ORDER, which is what makes the modelled
        complement `~Rm` and not all ones.
        """
        import struct
        import formal.arm64_proof_gen as G
        from formal.arm64 import encode_orn_xd_xn_xm, encode_mvn_xd_xn

        word = struct.unpack("<I", encode_mvn_xd_xn(0, 5))[0]
        self.assertEqual(word, 0xAA2503E0,
                         f"`encode_mvn_xd_xn(0, 5)` is {word:#010x}, not the "
                         f"0xAA2503E0 the assembler gives for `mvn x0, x5` "
                         f"(measured: clang assembles `mvn x0, x1` to "
                         f"0xAA2103E0, which is this encoding with Rm = 1). If "
                         f"the encoder moved, the row below is asserting about "
                         f"a word no image contains")
        idx = G._step_branch_index(word)
        self.assertEqual(
            idx, 33,
            f"`arm64_step` has no branch for the word `~x` lowers to "
            f"({word:#010x}): _step_branch_index says {idx}. That is the "
            f"unmodelled-word case -- proof generation refuses the whole "
            f"program -- and it is not a missing ARM feature, it is the "
            f"immediate/shifted-register encoding being confused")
        rhs = G._step_rhs(word, idx)
        # `Rn` is bits [9:5] = 31 (the zero register, which `arm64_reg` reads as
        # 0) and `Rm` is bits [20:16] = 5: OR NOT inverts the SECOND source, so
        # the complement belongs on register 5 and register 31 must not be the
        # one being complemented.
        self.assertIn("arm64_reg 31 s ||| ((arm64_reg 5 s) ^^^ 0xffffffffffffffff)",
                      rhs,
                      f"the modelled ORN puts the complement on the wrong "
                      f"source operand: {rhs}")
        # …and the ORN (immediate) encoding, which the model used to match, is
        # still not an ORN shifted register -- which is what makes a future
        # re-introduction visible rather than silent.
        self.assertIsNone(
            G._step_branch_index(0x0A200000 | 0x000003E0),
            "`0x0A200000` is being matched as a shifted-register ORN again")
        self.assertIsNotNone(
            G._step_branch_index(struct.unpack(
                "<I", encode_orn_xd_xn_xm(0, 7, 9))[0]),
            "`encode_orn_xd_xn_xm` emits a word the step table does not match, "
            "so a general ORN is unmodelled even though `MVN` is not")


TERNARY_PROGRAM = "def main(n):\n    return 1 if n > 3 else 0\n"


class TestAConditionalExpressionIsAValue(unittest.TestCase):
    """`a if c else b`: the model's two renderings, the AST's refusal, and the
    machine half's select — modelled, stepped, and generating.

    A conditional expression is the construct this file's sibling
    `bugs/FORMAL_a_conditional_expression_has_no_value_in_the_semantic_model.md`
    is about, and it is here rather than in that file because the subject is the
    same one this file is about: two renderings of a source construct that have
    to agree, and what happens when one of them cannot exist.

    Four things are pinned, and the last is the one that keeps the other three
    honest:

      * the UNTYPED model selects between the two words, at the condition's own
        signedness -- the comparison goes through `_cmp_go`, so `n > 3` on a
        signed `n` is the sign-flipped word order and not the unsigned one;
      * a NON-comparison condition is a test against zero, because Python's
        conditional expression tests truthiness (`_emit_truthy_word`'s rule on
        both backends) and not equality with zero;
      * the TYPED model carries the SELECTED word at the arms' common type, which
        is the one thing the typed path adds and the reason it cannot be the
        untyped term;
      * the arm64 machine half is modelled now: the select is `_STEP_CONDS`'s
        row 69, `arm64_step`'s last arm and `work_step_csel`, and the program
        GENERATES its proof with the step closed by the library lemma. What
        stays refused, by name, is the certificate wall for a CSEL-carrying
        MULTI-BRANCH function (bug fixed, doc deleted) — the certificate's size, not the select.
    """

    def test_the_untyped_model_selects_between_the_two_words(self):
        got = _models(TERNARY_PROGRAM, "main")
        self.assertIn("then (UInt64.ofNat 1) else (UInt64.ofNat 0)", got,
                      f"`1 if n > 3 else 0` does not model as a selection "
                      f"between 1 and 0:\n{got}")
        # The SIGN-FLIPPED comparison is the point: an unsigned `n > 3` would
        # be a model of a different program for every negative `n`, and this is
        # the same term `_cmp_go` hands the `if` this expression is nested in.
        self.assertIn("(n ^^^ (0x8000000000000000 : UInt64)) > "
                      "((UInt64.ofNat 3) ^^^ (0x8000000000000000 : UInt64))",
                      got,
                      f"the condition is not rendered at its own signedness:\n"
                      f"{got}")

    def test_a_truthy_condition_is_a_test_against_zero(self):
        got = _models("def main(n):\n    return 1 if n else 0\n", "main")
        self.assertIn("if (n ≠ 0) then (UInt64.ofNat 1) else (UInt64.ofNat 0)",
                      got,
                      f"`1 if n else 0` tests equality with zero instead of "
                      f"truthiness, so it is wrong for every `n` that is neither "
                      f"0 nor 1:\n{got}")

    def test_a_nested_conditional_nests(self):
        got = _models("def main(n):\n"
                      "    return 2 if n > 9 else (5 if n > 3 else 7)\n",
                      "main")
        self.assertEqual(got.count("if (") , 2,
                         f"a nested conditional expression is not two nested "
                         f"selections:\n{got}")
        self.assertIn("else (if ", got,
                      f"the inner selection is not the else arm:\n{got}")

    def test_the_typed_model_carries_the_selection_at_the_arms_common_type(self):
        """`Int8` and `Int32` select into a word kept at the common type.

        This is the typed model's own addition: the machine carries the value of
        a conditional expression at the operands' type, so a selection of two
        narrow words into a wide one has to be re-widened by the same
        `_t_wrap` every arithmetic operator in `_expr_go_t` uses. Without it the
        model computes a number the register does not hold.
        """
        got = _typed_model("def f(a: Int8, b: Int32) -> Int32:\n"
                           "    return a if a > b else b\n", "f")
        self.assertIn("(t32s (if ", got,
                      f"the selected word is not carried at the arms' common "
                      f"type:\n{got}")

    def test_the_ast_refuses_rather_than_fabricating_a_zero(self):
        """`MojoExpr` has no conditional constructor, and the AST must SAY so.

        The fall-through this replaces returned `MojoExpr.int 0`, which is not a
        gap in the proof but a bridge that agrees with the model about a
        DIFFERENT program: the emitted file carried
        `def ast := … [MojoStmt.return (MojoExpr.int 0)]` under a comment
        reading "mirrors source code" for a source that says `1 if n > 3 else
        0`. Raising is what lets the caller DROP the bridge, which is the right
        answer here — the model's half of the two layers is real, so refusing
        the whole proof would be refusing it for the AST's missing constructor.
        """
        import formal.arm64_proof_gen as G
        from formal.build import parse_module
        import fire_compiler as F

        fns = [f for f in parse_module(TERNARY_PROGRAM)
               if isinstance(f, F.FunctionDef)]
        with self.assertRaises(NotImplementedError) as caught:
            G._expr_ast(fns[0].body[0].value)
        self.assertIn("conditional form", str(caught.exception),
                      "the refusal does not name the limit it is refusing for")

    def test_the_bridge_is_omitted_with_the_reason_named(self):
        """x86-64 can carry the program, so the bridge is dropped, not refused.

        This is the end-to-end statement of the previous row: the file has a
        REAL model, no `ast` value at all, and a note naming the gap. The
        assertion that matters is the middle one — `def ast` must be absent,
        because the alternative is a fabricated mirror of the source sitting in
        the file under a comment that says it mirrors the source.
        """
        tmp = tempfile.mkdtemp(prefix="ternary-")
        try:
            for arch in ("x86_64",):
                path, err = _generate(tmp, TERNARY_PROGRAM, "tern_" + arch,
                                      arch=arch)
                self.assertIsNone(err, f"{arch}: {err}")
                text = _read(path)
                self.assertIn("AST bridge omitted", text,
                              f"{arch}: the file does not say the bridge is "
                              f"omitted:\n{text[:400]}")
                self.assertIn("conditional form", text,
                              f"{arch}: the note does not name the gap")
                self.assertNotIn("def ast :", text,
                                 f"{arch}: an `ast` value was emitted anyway, so "
                                 f"the bridge is not really omitted")
                self.assertIn("then (UInt64.ofNat 1) else (UInt64.ofNat 0)",
                              text,
                              f"{arch}: the model is not the selection, so the "
                              f"generator fell back to a placeholder")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_arm64_select_is_modelled_and_the_ternary_generates(self):
        """The machine half's word is modelled, and the program generates.

        `a if c else b` with pure operands is one `CSEL` on arm64; the class
        `(0xffe00c00, 0x9a800000)` is `_STEP_CONDS`'s row 69, `arm64_step`'s
        last arm, and the statement of `work_step_csel` in `lib/ProofLib.lean`
        — the select is a step the model takes, so a block's runs certificate
        is built from the word and the program GENERATES its proof, with the
        CSEL's step result closed by `exact`-ing the library lemma at the
        word. The row that was refused now refuses nothing.

        What this does not pin: a CSEL-carrying program whose run certificate
        exceeds `formal/lean.py`'s `PROOF_WALL_S` is still refused — the wall
        is the certificate's size, not the select, and
        (bug fixed, doc deleted)
        is the tracked leaf for it.
        """
        import struct
        import formal.arm64_proof_gen as G
        from formal.arm64 import encode_csel_xd_xm_cond
        from formal.arm64 import encode_cset_xd_cond

        word = struct.unpack("<I", encode_csel_xd_xm_cond(0, 1, 2, "ne"))[0]
        self.assertEqual((word >> 21) & 0x7ff, 0x4d4,
                         f"`encode_csel_xd_xm_cond(0, 1, 2, \"ne\")` is "
                         f"{word:#010x}, whose bits 31..21 are "
                         f"{bin((word >> 21) & 0x7ff)} and not the CSEL field "
                         f"the step table decodes — so the row claims a word "
                         f"the image does not contain")
        self.assertEqual(
            G._step_branch_index(word), 69,
            "the CSEL word no longer decodes to the model's select branch "
            "(`_STEP_CONDS`'s row 69, `work_step_csel`): a step the model "
            "takes is a step the certificate cannot build, and the program "
            "refuses again")
        # and a CSET word must not land on that row: its encoder sets bit 10,
        # which the class keeps clear — the two selects are disjoint by a bit
        cset = struct.unpack("<I", encode_cset_xd_cond(0, "ne"))[0]
        self.assertNotEqual(
            (cset & 0xffe00c00), 0x9a800000,
            "a CSET word satisfies the CSEL row's test, so the two selects "
            "share a word and one of them mis-steps")

        tmp = tempfile.mkdtemp(prefix="ternary-arm64-")
        try:
            path, err = _generate(tmp, TERNARY_PROGRAM, "tern_arm64",
                                  arch="arm64")
            self.assertIsNone(err,
                              "arm64 refuses the ternary, and the select is "
                              "modelled — so the refusal is something else; "
                              "re-measure which:\n" + (err or ""))
            self.assertIsNotNone(
                path,
                "arm64 generated no proof for the ternary (the select is "
                "modelled, so this is a different gap than the one the "
                "refusal used to name)")
            text = _read(path)
            self.assertIn("work_step_csel", text,
                          "the CSEL's step result is not closed by the "
                          "library lemma, so the step the model takes is not "
                          "the step the certificate steps")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_spill_is_not_attributed_to_the_conditional_expression(self):
        """A spill is not attributed to the conditional expression, and the
        spilling function proves.

        `STUR`/`LDUR` is the 9-bit-displacement form a frame access at a
        NEGATIVE offset needs, and a function with enough spilled locals to
        reach below the entry `sp` is the other unmodelled-word case the
        refusal mechanism names off the encoding. It has nothing to do with a
        conditional expression, and this row is why the mechanism does not
        assume the one construct this file is about: a message that blamed the
        ternary for a spill would send a reader to fix the wrong thing. The
        step table got arms for the pair on 2026-10-05 (`_STEP_CONDS` rows
        64/65, `work_step_ldur`/`work_step_stur`), so the spilling function
        GENERATES an arm64 proof now instead of being refused — the refusal
        half of this row retired with that; what stays pinned, re-measured
        2026-10-27, is the name read off the encoding and the absence of a
        `_ternary_go` blame in the word the mechanism would still name for it.

        Measured: twelve spilled locals is enough, and the words are
        `stur x0, [x29, #-0x58]` (`0xf81a83a0`) and `ldur` of the same shape.
        """
        locals_12 = "\n".join(f"    v{i} = {i} + n" for i in range(12))
        spill = ("def main(n):\n" + locals_12 + "\n    return "
                 + " + ".join(f"v{i}" for i in range(12)) + "\n")
        import formal.arm64_proof_gen as G
        import struct
        from formal.arm64 import encode_stur_xt_xn_imm, encode_ldur_xt_xn_imm
        for enc, want in ((encode_stur_xt_xn_imm, "STUR"),
                          (encode_ldur_xt_xn_imm, "LDUR")):
            word = struct.unpack("<I", enc(0, 29, -0x58))[0]
            name, why = G._unmodelled_instruction(word)
            self.assertEqual(name, want,
                             f"{want} is not what the refusal names for "
                             f"{word:#010x}")
            self.assertNotIn("_ternary_go", why,
                             f"a {want} would be blamed on the conditional "
                             f"expression:\n{why}")

        tmp = tempfile.mkdtemp(prefix="spill-arm64-")
        try:
            path, err = _generate(tmp, spill, "spill_arm64", arch="arm64")
            self.assertIsNotNone(path,
                                 "the spilling function is refused again, so "
                                 "`_STEP_CONDS` rows 64/65 "
                                 "(`work_step_ldur`/`work_step_stur`) stopped "
                                 "stepping:\n" + (err or ""))
            self.assertIsNone(err,
                              "the spilling function refused:\n" + (err or ""))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestTheConditionalExpressionModelTypechecks(unittest.TestCase):
    """The teeth for the row above: the file with a REAL ternary model checks.

    The text rows can all pass against a model nothing can be proved about —
    that is the failure this repository's own `test_formal_run.py` docstring
    records ("images dyld refused to load … every one of those produced a
    *correct proof* about code that could not run"). So this asks Lean.

    x86-64, and the reason is economy rather than a wall: arm64 models the
    select now (row 69, `work_step_csel` — the row above pins the generation,
    and the whole-file check of that file is the 12 GB line in
    `bugs/FORMAL_arm64_csel_is_not_modelled_so_the_step_table_cannot_
    claim_it.md`'s Status). What this pins on x86-64 is the half this file's
    subject is about — that the model a conditional expression produces is a
    term the generated file accepts, that the bridge really is absent rather
    than present and unproved, and that the two designed trust boundaries are
    the only holes.

    Skipped, loudly, without Lean or `lib/ProofLib.olean`.
    """

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the ternary "
                "typecheck. Run `python3 tools/suite.py prooflib` first.")
        from formal.lean import check_proof_cached
        cls.tmp = tempfile.mkdtemp(prefix="ternary-lean-")
        path, err = _generate(cls.tmp, TERNARY_PROGRAM, "tern_x86_64",
                              arch="x86_64")
        cls.error = err
        if err:
            cls.ok, cls.detail, cls.n = False, err, 0
            return
        ok, detail, _cached, n = check_proof_cached(path, repo_root=HERE)
        cls.ok, cls.detail, cls.n = ok, detail, n

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_file_with_a_conditional_expression_model_typechecks(self):
        self.assertTrue(self.ok, f"x86-64: {self.detail}")

    def test_the_only_holes_are_the_two_designed_trust_boundaries(self):
        self.assertEqual(self.n, 2,
                         f"the generated file admits {self.n} `sorry`; the "
                         f"x86-64 generator's two designed boundaries (the "
                         f"AST/model conformance theorem and the end-to-end "
                         f"one) are the only two this project admits, so a "
                         f"third is a hole nobody designed")


class TestBitwiseNotTheRunTestTypechecks(unittest.TestCase):
    """The teeth: `~n`'s run test `machine(n) = mojo n`, on BOTH backends.

    A `native_decide` run test is an evaluation of the model over the real
    instruction bytes, so it is the one assertion that cannot be satisfied by
    two wrong renderings of the same source. Before the fix it could not even be
    reached on arm64 (proof generation refused the program), and on the x86-64
    generator the same program's run test is what reported `is false` (the bug doc
    is deleted with its fix; the commit that landed this is the record).

    Skipped, loudly, when Lean or `lib/ProofLib.olean` is absent -- and that is
    a real gap in this file's coverage, because the fix it checks cannot be
    verified any other way: the text rows above would all pass against a model
    that no program could be proved about.
    """

    PROGRAMS = {"bnot": BITNOT_PROGRAM, "bnot_align": BITNOT_ALIGN_PROGRAM}

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the run-test "
                "typecheck. Run `make prooflib` (or `python3 tools/suite.py "
                "prooflib`) first -- every assertion below is about Lean "
                "accepting the generated run test, and none of it runs without "
                "it.")
        from formal.lean import check_proof_cached
        cls.tmp = tempfile.mkdtemp(prefix="bnot-lean-")
        cls.results = {}
        for name, src in cls.PROGRAMS.items():
            for arch in ("arm64", "x86_64"):
                p, err = _generate(cls.tmp, src, f"{name}_{arch}", arch=arch)
                if err:
                    cls.results[(name, arch)] = (False, err, 0)
                    continue
                ok, detail, _cached, n = check_proof_cached(p, repo_root=HERE)
                cls.results[(name, arch)] = (ok, detail, n)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_program_generates_and_its_run_test_typechecks(self):
        for (name, arch), (ok, detail, n) in sorted(self.results.items()):
            with self.subTest(program=name, arch=arch):
                self.assertTrue(
                    ok,
                    f"{name} on {arch}: {detail}\n\nThe run test is the only "
                    f"assertion here that cannot be satisfied by the model and "
                    f"the AST agreeing about the wrong program: a `native_decide` "
                    f"over `arm64_step`/`x86_step` and the emitted bytes. If it "
                    f"says `is false`, one of the two is not what the machine "
                    f"does.")
                self.assertLessEqual(n, 2,
                                     f"{name} on {arch}: the proof admits {n} "
                                     f"`sorry`; the x86-64 generator's two "
                                     f"designed trust boundaries are the only "
                                     f"two this project admits, and the arm64 "
                                     f"file admits none")


# ── the ROUTE the AST bridge's own doc measured, pinned against the toolchain ──
#
# The AST node is `MojoExpr.call name (args : List MojoExpr)` now, and the
# bridge refuses a call whose arguments no handler takes
# (`bugs/FORMAL_ast_bridge_cannot_state_a_user_call_of_two_or_more_arguments.md`).
# The widening named three routes, and the first was a "0.3-second experiment"
# (route 1, the one `lib/ProofLib.lean` uses). This class is those experiments:
# three Lean files, each answering one question, all of them
# things the NEXT worker would otherwise re-derive by hand.
#
# Why a test and not a paragraph in the bug doc.  All three answers are facts
# about the TOOLCHAIN, not about this tree, and each one is the kind that is
# expensive to re-derive and cheap to get wrong: (1) whether a `mutual` block
# with an explicit recursion over the argument list keeps `evalExpr` STRUCTURAL,
# which is the property every `rfl` in the library depends on; (2) what actually
# goes wrong with the `List.foldl` spelling the doc records having measured --
# and the answer is NOT the error message the doc quotes; (3) that `induction`
# cannot be used on a nested inductive at all, which is what forces
# `evalExpr_congr`'s rewrite.  A toolchain change flips (1) or (2), and then the
# doc's route list is stale in a way no reader would notice.
#
# No library, no `lib/ProofLib.olean`, 0.3 s a file: these are `Nat`s and a
# two-argument function type, which is the same shape `evalExpr`'s own signature
# has (`String -> UInt64 -> UInt64` is `String -> Nat -> Nat` here, so the
# HANDLER IS A PARAMETER exactly as it is in the library -- that is the half of
# the doc's experiment that does not reproduce).
#
# IF THIS CLASS FAILS: the toolchain changed, and the doc's route list has to be
# re-measured rather than re-read.  (Step 1 of that doc LANDED on 2026-05: the
# `mutual` route below is the one `lib/ProofLib.lean` uses, `evalExpr_call` and
# `liftMF` are re-stated over the list, and `evalExpr_congr` keeps its statement
# and changes only its proof -- via the recursor route pinned here.  The class
# stays because all four answers are facts about the TOOLCHAIN and not about
# this tree.)
NESTED_HEADER = """inductive E where
  | int (v : Nat)
  | var (n : String)
  | call (name : String) (args : List E)
"""

RFL_PROOFS = """def handler : String -> Nat -> Nat := fun n a => if n = "main" then a else 0
example : ev handler (fun _ => 0) (.call "main" [.int 1, .int 2]) = 2 := rfl
example : ev handler (fun _ => 0) (.int 5) = 5 := rfl
example : ev handler (fun _ => 0) (.call "other" [.int 1, .int 2]) = 0 := rfl
"""

# Route 1, the doc's first choice: a `mutual` block, with the argument fold
# written as an explicit recursion on `args` so the recursive application is a
# visible subterm.  The environment is a FUNCTION, as `MojoEnv` is
# (`String → UInt64`): the recursor route below states congruence pointwise
# (`∀ x, env x = env' x`), which is the hypothesis `evalExpr_congr` carries.
MUTUAL_DEFS = """mutual
  def ev (cf : String -> Nat -> Nat) (env : String -> Nat) (e : E) : Nat :=
    match e with
    | .int v => v
    | .var n => env n
    | .call n args => cf n (evArgs cf env args 1)
  def evArgs (cf : String -> Nat -> Nat) (env : String -> Nat) (args : List E) (acc : Nat) : Nat :=
    match args with
    | [] => acc
    | a :: as => evArgs cf env as (acc * ev cf env a)
end
"""

MUTUAL_ROUTE = MUTUAL_DEFS + "\n" + RFL_PROOFS

# The spelling the doc quotes a "failed to infer structural recursion" error
# for.  It is here because that error DOES NOT REPRODUCE: the file elaborates,
# and what it compiles to is a well-founded fixpoint that does not reduce -- so
# `evalExpr_int` and its 25 siblings lose `rfl` with nothing in the output
# pointing at the fold.
FOLDL_ROUTE = """def ev (cf : String -> Nat -> Nat) (env : String -> Nat) (e : E) : Nat :=
  match e with
  | .int v => v
  | .var n => env n
  | .call n args => cf n (args.foldl (fun acc a => acc * ev cf env a) 1)

""" + RFL_PROOFS

# What `evalExpr_congr` does today, on the same nested type.
INDUCTION_ROUTE = """theorem ev_congr (e1 e2 : E) (h : e1 = e2) : True := by
  induction e1 <;> trivial
"""


# The recursor route -- the route `evalExpr_congr` used while the AST node was
# narrow, and a toolchain fact of the same kind as the three above: `E.rec` is
# the COMBINED recursor, and it asks for a motive for the argument LIST as well
# as for the node, plus `nil`/`cons` alternatives.  A toolchain that made the
# recursor take only the node's motive would break any congruence proof in this
# shape, and the error would be an arity mismatch hundreds of lines from `E`.
# (The library's `evalExpr_congr` is stated over a pointwise-equal environment
# and now closes by `funext`; this fixture keeps the recursor route alive as
# the available alternative, and the `acc`-general list motive is what makes its
# `cons` case provable rather than an `ih` at the fold's initial accumulator.)
RECURSE_ROUTE = MUTUAL_DEFS + """
theorem ev_congr (cf : String -> Nat -> Nat) (e : E)
    {env env' : String -> Nat} (h : ∀ x, env x = env' x) : ev cf env e = ev cf env' e := by
  refine E.rec
    (motive_1 := fun e => ∀ {env env' : String -> Nat},
      (∀ x, env x = env' x) -> ev cf env e = ev cf env' e)
    (motive_2 := fun args => ∀ (acc : Nat) {env env' : String -> Nat},
      (∀ x, env x = env' x) -> evArgs cf env args acc = evArgs cf env' args acc)
    (fun v => by intro env env' hh; rfl)
    (fun n => by intro env env' hh; exact hh n)
    (fun n args ih => by intro env env' hh; simp only [ev, ih 1 hh])
    (fun acc => by intro env env' hh; rfl)
    (fun hd tl ih1 ih2 acc => by
      intro env env' hh
      simp only [evArgs, ih1 hh, ih2 (acc * ev cf env' hd) hh])
    e h

example : ∀ (cf : String -> Nat -> Nat) (env : String -> Nat) (e : E), ev cf env e = ev cf env e :=
  fun _ _ _ => rfl
"""


class TestTheNestedExprRoutes(unittest.TestCase):
    """The three Lean facts `MojoExpr.call (args : List MojoExpr)` depends on."""

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean:
            raise unittest.SkipTest("lean not installed (see ./lean-toolchain)")
        from formal.lean import run_lean
        cls.tmp = tempfile.mkdtemp(prefix="nested-expr-")

        def check(text):
            path = os.path.join(cls.tmp, "Case.lean")
            with open(path, "w") as f:
                f.write(NESTED_HEADER + "\n" + text)
            run = run_lean(lean, [os.path.basename(path)], cwd=cls.tmp)
            return run.returncode, (run.stdout or "") + (run.stderr or "")

        cls.mutual = check(MUTUAL_ROUTE)
        cls.foldl = check(FOLDL_ROUTE)
        cls.induction = check(INDUCTION_ROUTE)
        cls.recurse = check(RECURSE_ROUTE)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(getattr(cls, "tmp", ""), ignore_errors=True)

    def test_an_explicit_recursion_over_the_arguments_keeps_the_evaluator_reducible(self):
        """Route 1 WORKS: it elaborates, and every `rfl` still closes.

        The second half is the one that matters and the one the doc called out:
        "whether Lean's structural recursion then accepts the nested occurrence
        is a 0.3-second experiment ... it is the FIRST thing to try because it
        is the only route that leaves `evalExpr` reducible and every `rfl`
        intact". The three `rfl`s are the whole assertion: a two-argument call
        evaluated through the handler, a non-call node, and a name the handler
        does not answer -- so a version that reduced only the `call` case would
        fail the second of them.
        """
        rc, out = self.mutual
        self.assertEqual(rc, 0,
                         "the `mutual` + explicit-list-recursion route does not "
                         "elaborate, or an `rfl` in it failed:\n" + out)
        self.assertNotIn("error", out, "and it said no error:\n" + out)

    def test_the_fold_spelling_does_not_reduce_rather_than_failing_to_elaborate(self):
        """Route 3 is DEAD, and not for the reason the doc records.

        The doc quotes Lean's "failed to infer structural recursion ... Cannot
        use parameter #1" and attributes the whole consequence to it.  On this
        toolchain that error does not reproduce: the file ELABORATES, and the
        consequence arrives the quiet way instead -- `evalExpr` compiles to a
        well-founded fixpoint, so `rfl` fails even on `.int 5`, which is the
        shape every `evalExpr_*` lemma in `lib/ProofLib.lean` has.  A worker
        following the doc's quoted error would be looking for a message Lean
        does not print, and would read 26 `rfl` failures as 26 separate
        problems.
        """
        rc, out = self.foldl
        self.assertEqual(rc, 1,
                         "the fold spelling now ELABORATES and its `rfl`s hold, "
                         "so the toolchain changed and the doc's route list has "
                         "to be re-measured:\n" + out)
        self.assertIn("Type mismatch", out,
                      "and it failed for some reason other than a failed `rfl`:\n"
                      + out)
        self.assertNotIn("structural recursion", out,
                         "and it is not Lean's structural-recursion error after "
                         "all -- the doc quotes one, so a worker would go "
                         "looking for it:\n" + out)

    def test_the_COMBINED_recursor_takes_a_motive_for_the_LIST_too(self):
        """The combined-recursor route, pinned as available.

        `test_induction_cannot_be_used_on_a_nested_inductive` says `induction`
        is refused; this says what IS available instead, because "the recursor"
        is a pointer at ~200 different names and the one that works is the
        COMBINED `E.rec`, whose signature asks for a second motive over
        `List E` and two more alternatives (`nil`/`cons`).  Getting that wrong
        is an arity mismatch reported far from `MojoExpr`, and it is the only
        new Lean obligation of widening the node to carry a list.
        """
        rc, out = self.recurse
        self.assertEqual(rc, 0,
                         "`MojoExpr.rec` no longer takes a motive for the "
                         "argument list (or the nil/cons alternatives), so "
                         "`evalExpr_congr` needs a different proof -- most "
                         "likely a size function and a well-founded mutual "
                         "induction:\n" + out)
        self.assertNotIn("error", out, "and it said no error:\n" + out)

    def test_induction_cannot_be_used_on_a_nested_inductive(self):
        """What forces `evalExpr_congr`'s rewrite, pinned so it is not re-tried.

        The doc records this as a refusal with a pointer at the recursor.  It is
        here because it is the one fact of the three that a reader is most
        likely to believe has been fixed upstream, and because it is what makes
        step 1 more than 58 lines: the congruence lemma every generated
        `eval_eq_mojo` reaches has to keep its NAME and STATEMENT and change
        only its proof, or every generated proof moves with it.
        """
        rc, out = self.induction
        self.assertNotEqual(rc, 0,
                            "`induction` on a nested inductive now WORKS, so "
                            "`evalExpr_congr` may keep its proof and step 1 is "
                            "smaller than the doc says:\n" + out)
        self.assertIn("nested inductive", out,
                      "and it was refused for some reason other than the nesting:"
                      "\n" + out)


class TestBigbodyIsNotRefusedAsASameImageCall(unittest.TestCase):
    """`bigbody` has no call in its source, but the stack-floor trap that every
    compiled function carries ends in an unlinked `bl .` (the relocation is
    applied by the linker).  Before `2d4d7aed6` the walk read that as a
    same-image call to itself and refused the whole program ("same-image
    call: the call at 0x... -> 0x... cannot be followed").  Pins that
    `bigbody` generates a proof with no such refusal, so the bridge's
    bigbody-reading pins can reach their assertions."""

    def test_bigbody_generates_without_a_same_image_refusal(self):
        tmp = tempfile.mkdtemp(prefix="bigbody-refusal-")
        try:
            proof, err = _generate(tmp, PROGRAMS["bigbody"], "bigbody")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertIsNone(err, f"bigbody refused: {err}")
        self.assertIsNotNone(proof)


if __name__ == "__main__":
    unittest.main(verbosity=2)
