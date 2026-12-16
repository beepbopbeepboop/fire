import ProofLib

/-!
# Extern.lean — contracts for calls that leave the image, as HYPOTHESES

An extern callee (`strlen`, ...) is outside the image, so the model cannot run it
(`arm64_step` has no arm there).  What a proof can say about it is conditional on
the callee obeying its calling convention and its documented behaviour.  Those
conditions are stated here as `structure`s a generated theorem takes as a PREMISE
(never an axiom, never a `sorry`): the assumption sits in the theorem's signature
where the reader sees it.

This module has no `sorry` (it is not `Scaffold`) and depends on `ProofLib` only.
-/

/-- The NUL-terminated byte run at `addr` in `mem` has length `n`. -/
def cstring_at (mem : Nat → UInt8) (addr n : Nat) : Prop :=
  (∀ i, i < n → mem (addr + i) ≠ 0) ∧ mem (addr + n) = 0

theorem cstring_at_unique (mem : Nat → UInt8) (addr n m : Nat)
    (hn : cstring_at mem addr n) (hm : cstring_at mem addr m) : n = m := by
  rcases Nat.lt_trichotomy n m with h | h | h
  · exact absurd hn.2 (hm.1 n h)
  · exact h
  · exact absurd hm.2 (hn.1 m h)

/-- The NUL-terminated run at `addr` holds exactly the bytes `bs`: its length is
    the one `cstring_at` states (so the terminator and the non-NUL run are
    `cstring_at`'s, not a second definition), and byte `k` of the run is `bs[k]`.
    This is the predicate a constructor's pointer fields are read against: a run
    of `n` bytes that is only known by its length is not a fact about its text. -/
def cstringBytes_at (mem : Nat → UInt8) (addr : Nat) (bs : List UInt8) : Prop :=
  cstring_at mem addr bs.length ∧ ∀ k, k < bs.length → mem (addr + k) = bs[k]!

/-- Two byte-pinning facts at one address agree on the bytes: the lengths agree
    by `cstring_at_unique`, and then each byte is read from the same memory. -/
theorem cstring_bytes_unique (mem : Nat → UInt8) (addr : Nat) (bs bs' : List UInt8)
    (h : cstringBytes_at mem addr bs) (h2 : cstringBytes_at mem addr bs') :
    bs = bs' := by
  have hlen : bs.length = bs'.length := cstring_at_unique mem addr _ _ h.1 h2.1
  apply List.ext_getElem hlen
  intro k h1 h2'
  have a := h.2 k h1
  have b := h2.2 k (hlen ▸ h1)
  rw [getElem!_pos bs k h1] at a
  rw [getElem!_pos bs' k h2'] at b
  exact a.symm.trans b

/-- What returning from an extern call to `ret` means for the caller's state: the
    AAPCS64 callee-saved registers, `sp` and memory are as the caller left them. -/
structure ExternReturn (s s' : Arm64State) : Prop where
  pc_ret : s'.pc = s.x30.toNat
  sp_same : s'.sp = s.sp
  x19_same : s'.x19 = s.x19
  x20_same : s'.x20 = s.x20
  x29_same : s'.x29 = s.x29
  mem_same : s'.mem = s.mem

/-- The `strlen` contract as a HYPOTHESIS (never an axiom): `s` is the state at the
    callee's entry (after the `BL`), `s'` the state at its return. -/
structure StrlenReturns (s s' : Arm64State) (addr n : Nat) : Prop where
  ret : ExternReturn s s'
  arg : s.x0.toNat = addr
  str : cstring_at s.mem addr n
  res : s'.x0 = UInt64.ofNat n

theorem strlen_returns_len (s s' : Arm64State) (addr n : Nat)
    (h : StrlenReturns s s' addr n) : s'.x0 = UInt64.ofNat n := h.res

theorem strlen_result_unique (s s' s'' : Arm64State) (addr n m : Nat)
    (h : StrlenReturns s s' addr n) (h2 : StrlenReturns s s'' addr m) :
    n = m := cstring_at_unique s.mem addr n m h.str h2.str

/-! ## The epilogue after an extern call, over an ABSTRACT post-call state

The theorems a generated proof states about what follows a `BL` to an extern
(`<name>_post_extern_strlen_returns`) walk a short epilogue (`add sp`, `ldp`,
`ret`) from a state `s_ret` that is only known through its contract.  These are
the generic pieces: one `arm64_go_exit` iteration over a step that leaves `pc`
where it was, and the projections of a register write that the walk needs.
-/

/-- One `arm64_go_exit` iteration over a step that leaves `pc` where it was (the
    model's `arm64_step` does not advance it; the loop adds 4). -/
theorem go_exit_step_adv (st st' : Arm64State) (code : Nat → UInt8) (exit fuel : Nat)
    (hne : st.pc ≠ exit) (h : arm64_step st code = some st') (hpc : st'.pc = st.pc) :
    arm64_go_exit st code exit (fuel + 1) =
      arm64_go_exit { st' with pc := st.pc + 4 } code exit fuel := by
  have hf : ¬ (fuel + 1 = 0) := by omega
  rw [arm64_go_exit, if_neg hf, if_neg hne, h]
  simp only [hpc, if_true, Nat.add_sub_cancel]

theorem set_reg_pc_keeps (i : Nat) (s : Arm64State) (v : UInt64) :
    (arm64_set_reg i s v).pc = s.pc := by
  unfold arm64_set_reg
  split <;> simp_all

theorem set_reg_mem_keeps (i : Nat) (s : Arm64State) (v : UInt64) :
    (arm64_set_reg i s v).mem = s.mem := by
  unfold arm64_set_reg
  split <;> simp_all

theorem set_reg_sp_keeps (i : Nat) (s : Arm64State) (v : UInt64) :
    (arm64_set_reg i s v).sp = s.sp := by
  unfold arm64_set_reg
  split <;> simp_all

theorem set_reg_x0_keeps (i : Nat) (hi : i ≠ 0) (s : Arm64State) (v : UInt64) :
    (arm64_set_reg i s v).x0 = s.x0 := by
  unfold arm64_set_reg
  split <;> simp_all

theorem set_reg_x30_same (s : Arm64State) (v : UInt64) :
    (arm64_set_reg 30 s v).x30 = v := by
  unfold arm64_set_reg
  simp


/-! ## The write-back contract of a by-reference one-field setter

A method that takes a pointer to a cell in the CALLER's frame (`x0`) and a value
(`x1`) and stores the value there.  The contract is a DEFINITION of what the
method does, quantified over runs; whether a given image's method satisfies it
is what a finder certificate has to establish (and is the open obligation of
step 18's discharge).  Before 2026-11-08 this was an `opaque` predicate under two
`sorry` theorems in `Scaffold.lean`; `opaque` is an axiom as far as the trust
census is concerned, and the consequence below is a one-line proof, so the
honest shape is the definition plus the theorem.  Memo: the known-limits
list (doc deleted), §6.3.
-/

/-- `code`, entered at `entry` with `x0` the cell pointer `p` and `x1` the value
    `v`, runs to `exit_pc` having stored `v` in the cell and changed nothing
    outside the cell and the callee's stack window `[sp - W, sp)`.  The cell is
    the CALLER's word, so it lies above the window (`h_above`); `FrameFits` says
    the 8-byte cell does not wrap. (`Frame.FrameBelow` is the wrong premise here:
    it is for receiver frames at the callee's entry `sp`.) -/
def CellSetMethod (code : Nat → UInt8) (entry exit_pc W : Nat) : Prop :=
  ∀ (s s' : Arm64State) (p v : UInt64) (fuel : Nat),
    s.pc = entry → s.x0 = p → s.x1 = v →
    Frame.FrameFits p 1 → s.sp.toNat + W ≤ p.toNat →
    arm64_exec_go_exit s code exit_pc fuel = some s' →
    Frame.frameRead s'.mem p 0 = v ∧
    ∀ a, (a < p.toNat ∨ p.toNat + 8 ≤ a) →
      (a < s.sp.toNat - W ∨ s.sp.toNat ≤ a) → s'.mem a = s.mem a

/-- A call to a method satisfying `CellSetMethod` writes the cell and disturbs
    nothing else; the depth bound is the hypothesis `h_above`, never an axiom.
    Every RET of a multi-exit method returns through the same `x30`, so this one
    statement serves single- and multi-exit setters; what a multi-exit method owes
    is a per-RET case split in the proof of `CellSetMethod` itself. -/
theorem cell_writeback
    (s s' : Arm64State) (code : Nat → UInt8) (exit_pc fuel : Nat) (p v : UInt64) (W : Nat)
    (hmeth : CellSetMethod code s.pc exit_pc W)
    (hx0 : s.x0 = p) (hx1 : s.x1 = v)
    (hfit : Frame.FrameFits p 1)
    (h_above : s.sp.toNat + W ≤ p.toNat)
    (hrun : arm64_exec_go_exit s code exit_pc fuel = some s') :
    Frame.frameRead s'.mem p 0 = v ∧
    ∀ a, (a < p.toNat ∨ p.toNat + 8 ≤ a) →
      (a < s.sp.toNat - W ∨ s.sp.toNat ≤ a) → s'.mem a = s.mem a :=
  hmeth s s' p v fuel rfl hx0 hx1 hfit h_above hrun


/-! ## Walking a loop body that crosses blocks

A counting loop whose body contains the signed-overflow trap check (`subs …;
b.vs trap; b …`) is not one straight-line run: the `b.vs` is a conditional branch
that FALLS THROUGH while the counter is in range.  These are the generic pieces
a generated loop contract composes (`while_dec_exit_contract_lt`): run
composition, the intermediate-pc bookkeeping, and the one arithmetic fact that
makes the `b.vs` fall through.
-/

/-- `subs x, x, #1` does not set the overflow flag when `x` is below `2^63` and
    nonzero: `x - 1` stays in the signed range, so `b.vs` (condition 6) is not
    taken. -/
theorem subs_one_no_overflow (a : UInt64) (hlt : a.toNat < 9223372036854775808)
    (hne : a ≠ 0) :
    arm64_matches_condition 6 (arm64_subs_flags a 1) = false := by
  have h : a < 9223372036854775808 := by
    rw [UInt64.lt_iff_toNat_lt]; simpa using hlt
  unfold arm64_matches_condition arm64_subs_flags
  bv_normalize
  bv_decide

theorem runs_seq (code : Nat → UInt8) (a b : Nat) (s s1 s2 : Arm64State)
    (h1 : arm64_runs code a s = some s1) (h2 : arm64_runs code b s1 = some s2) :
    arm64_runs code (a + b) s = some s2 := by
  induction a generalizing s with
  | zero =>
    simp [arm64_runs] at h1
    subst h1
    simpa using h2
  | succ a ih =>
    rw [show a + 1 + b = (a + b) + 1 from by omega]
    unfold arm64_runs at h1 ⊢
    cases hstep : arm64_step s code with
    | none => rw [hstep] at h1; simp at h1
    | some s' =>
      rw [hstep] at h1
      simp only at h1 ⊢
      exact ih _ h1

/-- One step that CHANGES `pc` is a one-step run. -/
theorem runs_one_jump (code : Nat → UInt8) (s s' : Arm64State)
    (h : arm64_step s code = some s') (hne : s'.pc ≠ s.pc) :
    arm64_runs code 1 s = some s' := by
  unfold arm64_runs
  rw [h]
  simp [hne, arm64_runs]

theorem runs_after (code : Nat → UInt8) (a k : Nat) (s s1 : Arm64State)
    (h1 : arm64_runs code a s = some s1) :
    arm64_runs code (a + k) s = arm64_runs code k s1 := by
  induction a generalizing s with
  | zero =>
    simp [arm64_runs] at h1
    subst h1
    simp
  | succ a ih =>
    rw [show a + 1 + k = (a + k) + 1 from by omega]
    rw [arm64_runs.eq_2] at h1
    rw [arm64_runs.eq_2]
    cases hstep : arm64_step s code with
    | none => rw [hstep] at h1; simp at h1
    | some s' =>
      rw [hstep] at h1
      simp only at h1 ⊢
      exact ih _ h1

/-- No intermediate state of a composed run is at `exit`, from the two parts. -/
theorem mid_seq (code : Nat → UInt8) (exit a b : Nat) (s s1 : Arm64State)
    (h1 : arm64_runs code a s = some s1)
    (m1 : ∀ u < a, ∀ su, arm64_runs code u s = some su → su.pc ≠ exit)
    (m2 : ∀ u < b, ∀ su, arm64_runs code u s1 = some su → su.pc ≠ exit) :
    ∀ u < a + b, ∀ su, arm64_runs code u s = some su → su.pc ≠ exit := by
  intro u hu su hsu
  by_cases hua : u < a
  · exact m1 u hua su hsu
  · have hu' : u = a + (u - a) := by omega
    rw [hu', runs_after code a (u - a) s s1 h1] at hsu
    exact m2 (u - a) (by omega) su hsu

/-- A one-step segment: its only proper prefix is the empty run, i.e. `s` itself. -/
theorem mid_one (code : Nat → UInt8) (exit : Nat) (s : Arm64State) (h : s.pc ≠ exit) :
    ∀ u < 1, ∀ su, arm64_runs code u s = some su → su.pc ≠ exit := by
  intro u hu su hsu
  have : u = 0 := by omega
  subst this
  simp [arm64_runs] at hsu
  subst hsu
  exact h


/-! ## PEP 750 template constructors — heap predicates and contracts

A t-string's value is a `Template` (PEP 750), and the runtime builds one with
two constructors that live OUTSIDE the image (`mojo_interpolation_new`,
`mojo_template_new`, `runtime/fire_runtime.c`): each mallocs the struct it
returns, `strdup`s the texts it is handed, and copies the caller's pointer
arrays.  A `UInt64` word cannot name that object — which is why the proof
model refused a t-string for so long — so what a proof can say about these
calls has the same shape as the `strlen` contract above: a HYPOTHESIS over
the caller's arrays and the returned state, with the model's term
(`mojo_template_new` / `mojo_interpolation_new` in `ProofLib`) linked to the
machine only through a memory predicate, `TemplateAt` below.

The struct layout these predicates state is the C one, measured with
`offsetof` (2026-12-09):

    MojoTStrTemplate:       strings @ 0, interpolations @ 8, count @ 16
                            (sizeof 24)
    MojoTStrInterpolation:  value @ 0, expression @ 8, conversion @ 16,
                            format_spec @ 24  (sizeof 32)

The pointer fields are `UInt64` witnesses read back out of memory rather than
`Nat` parameters, because the constructor `strdup`s the texts: the record's
expression pointer is a COPY's address, not the caller's argument address, and
an existential over the read word is the only form that is true of the real
machine without pretending to know the allocator. -/

/-- The UTF-8 bytes of a Lean `String`: the bytes an interned `char *` run of
    that text holds in the image.  The image stores decoded text as UTF-8, so
    this — not `String.length` (characters) — is the content `cstringBytes_at`
    must pin for the fact to hold of the real image; for ASCII the two agree. -/
def utf8Bytes (s : String) : List UInt8 := s.toUTF8.toList

/-- A memory byte read as a `Char`.  The runtime's conversion field is one
    byte; `conversionOfChar` (ProofLib) reads a character, so this is the one
    place the two domains meet. -/
def byteToChar (b : UInt8) : Char := Char.ofNat b.toNat

/-- The runtime's conversion byte for a `Conversion` — `'r'`/`'s'`/`'a'`, and
    `0` for none — the inverse direction of `conversionOfChar` (ProofLib),
    which reads the byte as a character.  The two agree by
    `conversionOfChar_byteToChar` below, so the model's term and the machine
    struct's byte cannot drift apart in meaning. -/
def conversionByte (c : Conversion) : UInt8 :=
  match c with
  | Conversion.none => 0
  | Conversion.repr => 'r'.toUInt8
  | Conversion.str => 's'.toUInt8
  | Conversion.ascii => 'a'.toUInt8

theorem conversionByte_none : conversionByte Conversion.none = 0 := rfl
theorem conversionByte_repr : conversionByte Conversion.repr = 'r'.toUInt8 := rfl
theorem conversionByte_str : conversionByte Conversion.str = 's'.toUInt8 := rfl
theorem conversionByte_ascii : conversionByte Conversion.ascii = 'a'.toUInt8 := rfl

/-- The byte→character→conversion round trip is the identity: the byte
    `conversionByte` writes is the character `conversionOfChar` reads back to
    the same `Conversion`. -/
theorem conversionOfChar_byteToChar (c : Conversion) :
    conversionOfChar (byteToChar (conversionByte c)) = c := by
  cases c <;> decide

/-- The conversion byte determines the `Conversion`: the four bytes are
    distinct, so a struct byte pins the model's field. -/
theorem conversionByte_injective (c d : Conversion)
    (h : conversionByte c = conversionByte d) : c = d := by
  cases c <;> cases d
  all_goals first
    | rfl
    | exfalso; exact absurd h (by decide)

/-- One `Interpolation` record at `addr` in `mem`: the C struct holding the
    evaluated value word, a pointer to the expression's NUL-terminated run,
    the conversion byte, and a pointer to the format spec's run.  The two
    pointers are `strdup` copies' addresses (existential witnesses), not the
    caller's argument addresses. -/
def InterpolationAt (mem : Nat → UInt8) (addr : Nat) (i : Interpolation) : Prop :=
  mem_read_u64 mem addr = i.value ∧
  (∃ e : UInt64, mem_read_u64 mem (addr + 8) = e ∧
    cstringBytes_at mem e.toNat (utf8Bytes i.expression)) ∧
  mem (addr + 16) = conversionByte i.conversion ∧
  (∃ s : UInt64, mem_read_u64 mem (addr + 24) = s ∧
    cstringBytes_at mem s.toNat (utf8Bytes i.format_spec))

/-- The `Template` struct at `addr` in `mem`: the C `MojoTStrTemplate` whose
    `count` word is the number of interpolations, whose strings-pointer array
    has `count + 1` slots with the `i`-th pointing at the `i`-th literal's
    run, and whose interpolations-pointer array's `i`-th slot points at an
    `InterpolationAt` record.  This is the predicate a constructor contract's
    result field states, and the link between the machine and the model's
    term: the Template a program's t-string denotes IS `TemplateAt`'s
    witness for `mojo_template_new`'s arguments. -/
def TemplateAt (mem : Nat → UInt8) (addr : Nat) (t : Template) : Prop :=
  (∃ sa : UInt64, mem_read_u64 mem addr = sa ∧
    ∀ i ≤ t.interpolations.length,
      ∃ p : UInt64, mem_read_u64 mem (sa.toNat + 8 * i) = p ∧
        cstringBytes_at mem p.toNat (utf8Bytes (t.strings.getD i ""))) ∧
  (∃ ia : UInt64, mem_read_u64 mem (addr + 8) = ia ∧
    ∀ i < t.interpolations.length,
      InterpolationAt mem
        ((mem_read_u64 mem (ia.toNat + 8 * i)).toNat)
        (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none ""))) ∧
  mem_read_u64 mem (addr + 16) = UInt64.ofNat t.interpolations.length

/-- Two `Interpolation` records at the SAME address in the same memory agree on
    every field `InterpolationAt` pins: the value word, the conversion (the byte
    determines it), and the two runs' UTF-8 BYTES.  Both runs are read through
    the struct's OWN pointers, which are the same words in both readings, so
    `cstring_bytes_unique` applies at the same addresses.  Equal bytes are the
    text: two records with different expression texts cannot share an address. -/
theorem interpolation_at_agrees {mem : Nat → UInt8} {addr : Nat}
    {i j : Interpolation}
    (h : InterpolationAt mem addr i) (h2 : InterpolationAt mem addr j) :
    i.value = j.value ∧ i.conversion = j.conversion ∧
    utf8Bytes i.expression = utf8Bytes j.expression ∧
    utf8Bytes i.format_spec = utf8Bytes j.format_spec := by
  obtain ⟨hv, ⟨e, he, ce⟩, hc, ⟨s, hs, cs⟩⟩ := h
  obtain ⟨hv2, ⟨e2, he2, ce2⟩, hc2, ⟨s2, hs2, cs2⟩⟩ := h2
  -- The two readings of the struct's pointer words are the SAME words, so
  -- the run addresses they name are equal — and once they are, the two
  -- `cstringBytes_at` facts are at one address, which is
  -- `cstring_bytes_unique`'s premise.  `subst` rather than a transport: the
  -- addresses are the ones the runs are stated AT, so rewriting under the
  -- predicate is the whole move.
  have hep : e = e2 := he.symm.trans he2
  have hsp : s = s2 := hs.symm.trans hs2
  subst hep
  subst hsp
  exact ⟨hv.symm.trans hv2,
         conversionByte_injective _ _ (hc.symm.trans hc2),
         cstring_bytes_unique mem e.toNat _ _ ce ce2,
         cstring_bytes_unique mem s.toNat _ _ cs cs2⟩

/-- The count word two `TemplateAt` readings of one address agree on, as a
    natural-number equality: exact under the (always-true-in-practice) bound
    that a list's length fits a `UInt64`, which is what the C `int64_t count`
    field assumes too. -/
theorem template_at_count_agrees {mem : Nat → UInt8} {addr : Nat}
    {t u : Template} (h : TemplateAt mem addr t) (h2 : TemplateAt mem addr u)
    (ht : t.interpolations.length < 2^64) (hu : u.interpolations.length < 2^64) :
    t.interpolations.length = u.interpolations.length := by
  have h1 : UInt64.ofNat t.interpolations.length
      = mem_read_u64 mem (addr + 16) := (h.2.2).symm
  have h2' : UInt64.ofNat u.interpolations.length
      = mem_read_u64 mem (addr + 16) := (h2.2.2).symm
  have h_eq : (UInt64.ofNat t.interpolations.length).toNat
      = (UInt64.ofNat u.interpolations.length).toNat :=
    congrArg UInt64.toNat (h1.trans h2'.symm)
  -- `(UInt64.ofNat n).toNat` IS `n % 2^64` definitionally (the constructor
  -- reduces and the projection reads the field), so `h_eq` restates as the
  -- two lengths' residues, and the bounds remove them.
  have h_res : t.interpolations.length % 2^64
      = u.interpolations.length % 2^64 := h_eq
  rw [Nat.mod_eq_of_lt ht, Nat.mod_eq_of_lt hu] at h_res
  exact h_res

/-- Two `TemplateAt` readings of one address agree on the Template's pinned
    fields.  `TemplateAt` pins the strings only as far as the count (`i ≤ count`
    literal runs, the `count + 1`-slot array), not the list's full length, so
    the conclusion is stated over exactly that range rather than as
    `t.strings = t'.strings`: the image holds no bytes beyond it, and two texts
    with the same UTF-8 bytes are the same text.  Each interpolation's value,
    conversion and run bytes agree at every index the count covers.  The
    interpolation slots are read through the SAME pointer words in both readings
    (`TemplateAt`'s own array), so `interpolation_at_agrees` applies per index. -/
theorem template_at_agrees {mem : Nat → UInt8} {addr : Nat}
    {t u : Template} (h : TemplateAt mem addr t) (h2 : TemplateAt mem addr u)
    (ht : t.interpolations.length < 2^64) (hu : u.interpolations.length < 2^64) :
    t.interpolations.length = u.interpolations.length ∧
    (∀ i ≤ t.interpolations.length,
      utf8Bytes (t.strings.getD i "") = utf8Bytes (u.strings.getD i "")) ∧
    (∀ i < t.interpolations.length,
      (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")).value
        = (u.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")).value ∧
      (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")).conversion
        = (u.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")).conversion ∧
      utf8Bytes (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")).expression
        = utf8Bytes (u.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")).expression ∧
      utf8Bytes (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")).format_spec
        = utf8Bytes (u.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")).format_spec) := by
  have hlen := template_at_count_agrees h h2 ht hu
  refine ⟨hlen, ?_, ?_⟩
  · -- The literal runs: the same slot words (the array pointer is one word of
    -- `mem`), so the same run addresses, so `cstring_bytes_unique`.
    obtain ⟨⟨sa, hsa, hstr⟩, _, _⟩ := h
    obtain ⟨⟨sa2, hsa2, hstr2⟩, _, _⟩ := h2
    have hsaeq : sa = sa2 := hsa.symm.trans hsa2
    subst hsaeq
    intro i hi
    have hi2 : i ≤ u.interpolations.length := hlen ▸ hi
    obtain ⟨p, hp, cp⟩ := hstr i hi
    obtain ⟨p2, hp2, cp2⟩ := hstr2 i hi2
    have hpeq : p = p2 := hp.symm.trans hp2
    subst hpeq
    exact cstring_bytes_unique mem p.toNat _ _ cp cp2
  · obtain ⟨_, ⟨ia, hia, hrec⟩, _⟩ := h
    obtain ⟨_, ⟨ia2, hia2, hrec2⟩, _⟩ := h2
    have hiaeq : ia = ia2 := hia.symm.trans hia2
    subst hiaeq
    intro i hi
    have hi2 : i < u.interpolations.length := hlen ▸ hi
    obtain ⟨hv, hc, he, hs⟩ := interpolation_at_agrees (hrec i hi) (hrec2 i hi2)
    exact ⟨hv, hc, he, hs⟩

/-- READBACK, strings: from a `TemplateAt` fact, the word a machine read of
    `t.strings[i]` loads — the strings-array pointer word at the struct, the
    slot word at `8 * i` in that array, and the literal run that slot points
    at.  This is the heap-read half of the constructor tie: `TemplateAt` pins
    the array and the runs, and a read of the field is those two loads.  The
    proof generator's per-read theorems are this lemma instantiated (the
    chain theorem supplies the `TemplateAt` hypothesis at the constructor's
    returned state), so the read of a heap array has a stated, proved shape
    rather than a word the model cannot name. -/
theorem template_strings_read {mem : Nat → UInt8} {addr : Nat} {t : Template}
    (h : TemplateAt mem addr t) (i : Nat)
    (hi : i ≤ t.interpolations.length) :
    ∃ sa p : UInt64, mem_read_u64 mem addr = sa ∧
      mem_read_u64 mem (sa.toNat + 8 * i) = p ∧
      cstringBytes_at mem p.toNat (utf8Bytes (t.strings.getD i "")) := by
  obtain ⟨⟨sa, hsa, hstr⟩, _, _⟩ := h
  obtain ⟨p, hp, cp⟩ := hstr i hi
  exact ⟨sa, p, hsa, hp, cp⟩

/-- READBACK, interpolations: from a `TemplateAt` fact, the record word a
    machine read of `t.interpolations[i]` loads — the interpolations-array
    pointer word at the struct, the slot word at `8 * i` in that array, and
    the `InterpolationAt` record that slot points at.  The field reads
    (`.value`, `.expression`, `.conversion`, `.format_spec`) are projections
    of that record (`InterpolationAt`'s own components), which is how the
    proof generator states them. -/
theorem template_interpolation_read {mem : Nat → UInt8} {addr : Nat} {t : Template}
    (h : TemplateAt mem addr t) (i : Nat)
    (hi : i < t.interpolations.length) :
    ∃ ia rec : UInt64, mem_read_u64 mem (addr + 8) = ia ∧
      mem_read_u64 mem (ia.toNat + 8 * i) = rec ∧
      InterpolationAt mem rec.toNat
        (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")) := by
  obtain ⟨_, ⟨ia, hia, hrec⟩, _⟩ := h
  exact ⟨ia, mem_read_u64 mem (ia.toNat + 8 * i), hia, rfl, hrec i hi⟩

/-! ## Entry-state transport: `TemplatePinned` and the `templatePinned` lemma

The constructor chain concludes `TemplateAt` at the memory of the state the
constructor RETURNED to.  A callee, however, reads the Template at its ENTRY
state — after the caller's argument-setup segment (register moves and frame
stores) has run, and that segment changes memory extensionally (the callee's
frame slots are written).  What the entry state needs is not the chain's
memory but the same pinned BYTES in its own: the struct words, the array slot
words, and every run the pointers name.  `TemplatePinned mem mem'` states
exactly that byte agreement (over the addresses `TemplateAt` reads, named
through `mem`'s own pointer words, so the two memories cannot disagree about
WHICH addresses are pinned), and `templatePinned` transports a `TemplateAt`
fact across it — the entry-state form of the chain's conclusion.  Whether a
given argument-setup segment preserves the pinned bytes is a hypothesis
(`TemplatePinned` itself, stated in the generated theorem's signature), never
an axiom: this lemma is the transport, and discharging the agreement from a
walked segment is the call-step composition's remaining half. -/

/-- Two memories whose 8 bytes at `a` agree read the same word there. -/
theorem mem_read_u64_eq_of_agree {mem mem' : Nat → UInt8} {a : Nat}
    (h : ∀ k, k < 8 → mem' (a + k) = mem (a + k)) :
    mem_read_u64 mem' a = mem_read_u64 mem a := by
  unfold mem_read_u64
  have e0 := h 0 (by omega)
  simp only [Nat.add_zero] at e0
  rw [e0, h 1 (by omega), h 2 (by omega), h 3 (by omega),
      h 4 (by omega), h 5 (by omega), h 6 (by omega), h 7 (by omega)]

/-- Byte agreement on `[addr, addr + n)` transports a byte-pinning run fact:
the non-NUL prefix, the terminator, and every pinned byte are read at offsets
`≤ bs.length`, which is exactly the agreed range. -/
theorem cstringBytes_at_of_agree {mem mem' : Nat → UInt8} {addr : Nat}
    {bs : List UInt8}
    (h : ∀ k, k ≤ bs.length → mem' (addr + k) = mem (addr + k))
    (hc : cstringBytes_at mem addr bs) : cstringBytes_at mem' addr bs :=
  ⟨⟨fun i hi => by rw [h i (by omega)]; exact hc.1.1 i hi,
    by rw [h bs.length (by omega)]; exact hc.1.2⟩,
   fun k hk => by rw [h k (by omega)]; exact hc.2 k hk⟩

/-- `mem'` agrees with `mem` on every byte `InterpolationAt` reads for this
record: the 32 struct bytes, and both runs (through `mem`'s own pointer
words, terminators included). -/
def InterpolationPinned (mem mem' : Nat → UInt8) (addr : Nat)
    (i : Interpolation) : Prop :=
  (∀ k, k < 32 → mem' (addr + k) = mem (addr + k)) ∧
  (∀ k, k ≤ (utf8Bytes i.expression).length →
    mem' ((mem_read_u64 mem (addr + 8)).toNat + k)
      = mem ((mem_read_u64 mem (addr + 8)).toNat + k)) ∧
  (∀ k, k ≤ (utf8Bytes i.format_spec).length →
    mem' ((mem_read_u64 mem (addr + 24)).toNat + k)
      = mem ((mem_read_u64 mem (addr + 24)).toNat + k))

/-- `mem'` agrees with `mem` on every byte `TemplateAt` reads for this
Template: the 24 struct bytes (strings/interpolations/count words), each
strings slot word and its run, and each interpolations slot word together
with its record's pinned bytes (`InterpolationPinned`).  All pointer
addresses are named through `mem`'s reads, so the pinned set is one set of
addresses, not two readings that could drift. -/
def TemplatePinned (mem mem' : Nat → UInt8) (addr : Nat) (t : Template) : Prop :=
  (∀ k, k < 24 → mem' (addr + k) = mem (addr + k)) ∧
  (∀ i ≤ t.interpolations.length,
    (∀ k, k < 8 → mem' ((mem_read_u64 mem addr).toNat + 8 * i + k)
                = mem ((mem_read_u64 mem addr).toNat + 8 * i + k)) ∧
    (∀ k, k ≤ (utf8Bytes (t.strings.getD i "")).length →
      mem' ((mem_read_u64 mem ((mem_read_u64 mem addr).toNat + 8 * i)).toNat + k)
        = mem ((mem_read_u64 mem ((mem_read_u64 mem addr).toNat + 8 * i)).toNat + k))) ∧
  (∀ i < t.interpolations.length,
    (∀ k, k < 8 → mem' ((mem_read_u64 mem (addr + 8)).toNat + 8 * i + k)
                = mem ((mem_read_u64 mem (addr + 8)).toNat + 8 * i + k)) ∧
    InterpolationPinned mem mem'
      (mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)).toNat
      (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")))

/-- Shifted byte agreement: agreement on `[a, a + n)` restricts to any
8-byte window inside it.  The window form `mem_read_u64` transport needs. -/
theorem agree_window {mem mem' : Nat → UInt8} {a n off : Nat}
    (h : ∀ k, k < n → mem' (a + k) = mem (a + k)) (ho : off + 8 ≤ n) :
    ∀ k, k < 8 → mem' ((a + off) + k) = mem ((a + off) + k) := by
  intro k hk
  have hh := h (off + k) (by omega)
  rwa [show a + (off + k) = a + off + k by omega] at hh

/-- An `InterpolationAt` fact transports across pinned agreement: the value
word, both pointer words and the conversion byte are reads inside the agreed
32 struct bytes, and both runs transport by `cstringBytes_at_of_agree`. -/
theorem interpolationAt_of_interpolationPinned {mem mem' : Nat → UInt8}
    {addr : Nat} {i : Interpolation}
    (hP : InterpolationPinned mem mem' addr i)
    (h : InterpolationAt mem addr i) : InterpolationAt mem' addr i := by
  obtain ⟨hv, ⟨e, he, ce⟩, hc, ⟨s, hs, cs⟩⟩ := h
  obtain ⟨hrec, hexpr, hspec⟩ := hP
  rw [he] at hexpr
  rw [hs] at hspec
  refine ⟨?_, ⟨e, ?_, cstringBytes_at_of_agree hexpr ce⟩, ?_,
          ⟨s, ?_, cstringBytes_at_of_agree hspec cs⟩⟩
  · rw [mem_read_u64_eq_of_agree (fun k hk => hrec k (by omega))]
    exact hv
  · rw [mem_read_u64_eq_of_agree (agree_window hrec (by omega : 8 + 8 ≤ 32))]
    exact he
  · have hh := hrec 16 (by omega)
    rw [show addr + 16 = addr + 16 from rfl] at hh
    rw [hh]; exact hc
  · rw [mem_read_u64_eq_of_agree (agree_window hrec (by omega : 24 + 8 ≤ 32))]
    exact hs

/-- THE `templatePinned` LEMMA (entry-state transport): a `TemplateAt` fact
at `mem` is a `TemplateAt` fact at `mem'` whenever `mem'` agrees with `mem`
on every byte the fact reads (`TemplatePinned`).  The struct words transport
by the 24-byte agreement, each slot word by its 8-byte agreement, each run by
`cstringBytes_at_of_agree`, and each record by
`interpolationAt_of_interpolationPinned` — at the SAME addresses, because the
pointer words the addresses are read through agree.  Instantiated with
`mem'` the callee entry state's memory, this is the entry-state form of a
constructor chain's conclusion; the pinned agreement itself remains the
caller's hypothesis to supply (the argument-setup segment's stores are
outside the pinned set or they are not — the lemma does not pretend). -/
theorem templatePinned {mem mem' : Nat → UInt8} {addr : Nat} {t : Template}
    (hP : TemplatePinned mem mem' addr t)
    (h : TemplateAt mem addr t) : TemplateAt mem' addr t := by
  obtain ⟨⟨sa, hsa, hstr⟩, ⟨ia, hia, hrec⟩, hcount⟩ := h
  obtain ⟨hstruct, hstrings, hinterps⟩ := hP
  have hsa' : mem_read_u64 mem' addr = sa := by
    rw [mem_read_u64_eq_of_agree (fun k hk => hstruct k (by omega))]
    exact hsa
  have hia' : mem_read_u64 mem' (addr + 8) = ia := by
    rw [mem_read_u64_eq_of_agree (agree_window hstruct (by omega : 8 + 8 ≤ 24))]
    exact hia
  refine ⟨⟨sa, hsa', ?_⟩, ⟨ia, hia', ?_⟩, ?_⟩
  · intro i hi
    obtain ⟨hslot, hrun⟩ := hstrings i hi
    rw [hsa] at hslot hrun
    obtain ⟨p, hp, cp⟩ := hstr i hi
    rw [hp] at hrun
    refine ⟨p, ?_, cstringBytes_at_of_agree hrun cp⟩
    rw [mem_read_u64_eq_of_agree hslot]
    exact hp
  · intro i hi
    obtain ⟨hslot, hpin⟩ := hinterps i hi
    rw [hia] at hslot hpin
    have hrecmem : InterpolationAt mem
        (mem_read_u64 mem (ia.toNat + 8 * i)).toNat
        (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none "")) :=
      hrec i hi
    have hslot' : mem_read_u64 mem' (ia.toNat + 8 * i)
        = mem_read_u64 mem (ia.toNat + 8 * i) :=
      mem_read_u64_eq_of_agree hslot
    rw [hslot']
    exact interpolationAt_of_interpolationPinned hpin hrecmem
  · rw [mem_read_u64_eq_of_agree (agree_window hstruct (by omega : 16 + 8 ≤ 24))]
    exact hcount

/-! ## Composing pinned agreement: the walked-segment toolkit (round 28)

`templatePinned` transports across ONE agreement.  A real argument-setup
segment is a SEQUENCE of stores between the constructor's return and the
callee's entry, so the composition needs the agreement's algebra: it is
reflexive (`templatePinned_refl`), transitive (`templatePinned_trans` —
the pointer words the pinned set is named through agree at each hop, so
the two hops pin the same addresses), and preserved by a single 8-byte
store outside the pinned set (`templatePinned_mem_write_u64_outside`).
The interface a byte-wise walk supplies is pointwise: `TemplatePinnedAddr`
names the pinned bytes one at a time, `templatePinned_of_pinnedAddr_agree`
builds the structured agreement from pointwise agreement on them, and
`templatePinned_pinnedAddr` projects it back.  What these lemmas do NOT
supply is the disjointness premise itself (the segment's stores lie
outside the pinned heap bytes — a heap-vs-frame freshness fact no
contract here states yet); that premise is exactly where the remaining
call-step composition sits, named in the generated companions'
signatures rather than smuggled. -/

/-- One byte `InterpolationAt` reads for this record: the 32 struct bytes,
and both runs through `mem`'s own pointer words (terminators included). -/
def InterpolationPinnedAddr (mem : Nat → UInt8) (addr : Nat)
    (i : Interpolation) (x : Nat) : Prop :=
  (addr ≤ x ∧ x < addr + 32) ∨
  ((mem_read_u64 mem (addr + 8)).toNat ≤ x ∧
    x ≤ (mem_read_u64 mem (addr + 8)).toNat +
      (utf8Bytes i.expression).length) ∨
  ((mem_read_u64 mem (addr + 24)).toNat ≤ x ∧
    x ≤ (mem_read_u64 mem (addr + 24)).toNat +
      (utf8Bytes i.format_spec).length)

/-- One byte `TemplateAt` reads for this Template: the 24 struct bytes,
each strings slot word and its run (through `mem`'s pointer words), and
each interpolations slot word with its record's pinned bytes. -/
def TemplatePinnedAddr (mem : Nat → UInt8) (addr : Nat) (t : Template)
    (x : Nat) : Prop :=
  (addr ≤ x ∧ x < addr + 24) ∨
  (∃ i, i ≤ t.interpolations.length ∧
    ((mem_read_u64 mem addr).toNat + 8 * i ≤ x ∧
      x < (mem_read_u64 mem addr).toNat + 8 * i + 8)) ∨
  (∃ i, i ≤ t.interpolations.length ∧
    (mem_read_u64 mem ((mem_read_u64 mem addr).toNat + 8 * i)).toNat ≤ x ∧
    x ≤ (mem_read_u64 mem ((mem_read_u64 mem addr).toNat + 8 * i)).toNat +
      (utf8Bytes (t.strings.getD i "")).length) ∨
  (∃ i, i < t.interpolations.length ∧
    ((mem_read_u64 mem (addr + 8)).toNat + 8 * i ≤ x ∧
      x < (mem_read_u64 mem (addr + 8)).toNat + 8 * i + 8)) ∨
  (∃ i, i < t.interpolations.length ∧
    InterpolationPinnedAddr mem
      (mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)).toNat
      (t.interpolations.getD i (mojo_interpolation_new 0 "" Conversion.none ""))
      x)

/-- Structured pinned agreement from pointwise agreement on the pinned
bytes: each component of `TemplatePinned` is one of the pointwise cases
at offset `k` from its base. -/
theorem templatePinned_of_pinnedAddr_agree {mem mem' : Nat → UInt8}
    {addr : Nat} {t : Template}
    (h : ∀ x, TemplatePinnedAddr mem addr t x → mem' x = mem x) :
    TemplatePinned mem mem' addr t := by
  refine ⟨?_, ?_, ?_⟩
  · intro k hk
    exact h (addr + k) (Or.inl ⟨by omega, by omega⟩)
  · intro i hi
    refine ⟨fun k hk => h _ (Or.inr (Or.inl ⟨i, hi, by omega, by omega⟩)),
            fun k hk => h _ (Or.inr (Or.inr (Or.inl ⟨i, hi, by omega, by omega⟩)))⟩
  · intro i hi
    refine ⟨fun k hk => h _ (Or.inr (Or.inr (Or.inr (Or.inl ⟨i, hi, by omega, by omega⟩)))),
            ?_⟩
    refine ⟨fun k hk => h _ (Or.inr (Or.inr (Or.inr (Or.inr
              ⟨i, hi, Or.inl ⟨by omega, by omega⟩⟩)))),
            fun k hk => h _ (Or.inr (Or.inr (Or.inr (Or.inr
              ⟨i, hi, Or.inr (Or.inl ⟨by omega, by omega⟩)⟩)))),
            fun k hk => h _ (Or.inr (Or.inr (Or.inr (Or.inr
              ⟨i, hi, Or.inr (Or.inr ⟨by omega, by omega⟩)⟩))))⟩

/-- Pinned agreement projects to pointwise agreement on the pinned bytes
(the converse reading of `templatePinned_of_pinnedAddr_agree`). -/
theorem templatePinned_pinnedAddr {mem mem' : Nat → UInt8} {addr : Nat}
    {t : Template} (hP : TemplatePinned mem mem' addr t) :
    ∀ x, TemplatePinnedAddr mem addr t x → mem' x = mem x := by
  obtain ⟨hstruct, hstrings, hinterps⟩ := hP
  intro x hx
  unfold TemplatePinnedAddr at hx
  rcases hx with h | ⟨i, hi, h1, h2⟩ | ⟨i, hi, h1, h2⟩ | ⟨i, hi, h1, h2⟩ |
    ⟨i, hi, hrec⟩
  · have hh := hstruct (x - addr) (by omega)
    rwa [show addr + (x - addr) = x by omega] at hh
  · obtain ⟨hslot, _⟩ := hstrings i hi
    have hh := hslot (x - ((mem_read_u64 mem addr).toNat + 8 * i)) (by omega)
    rwa [show (mem_read_u64 mem addr).toNat + 8 * i +
        (x - ((mem_read_u64 mem addr).toNat + 8 * i)) = x by omega] at hh
  · obtain ⟨_, hrun⟩ := hstrings i hi
    have hh := hrun (x - (mem_read_u64 mem
      ((mem_read_u64 mem addr).toNat + 8 * i)).toNat) (by omega)
    rwa [show (mem_read_u64 mem
        ((mem_read_u64 mem addr).toNat + 8 * i)).toNat +
        (x - (mem_read_u64 mem
          ((mem_read_u64 mem addr).toNat + 8 * i)).toNat) = x by omega] at hh
  · obtain ⟨hslot, _⟩ := hinterps i hi
    have hh := hslot (x - ((mem_read_u64 mem (addr + 8)).toNat + 8 * i))
      (by omega)
    rwa [show (mem_read_u64 mem (addr + 8)).toNat + 8 * i +
        (x - ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)) = x by omega] at hh
  · obtain ⟨_, hpin⟩ := hinterps i hi
    obtain ⟨hrec32, hexpr, hspec⟩ := hpin
    unfold InterpolationPinnedAddr at hrec
    rcases hrec with h | h | h
    · have hh := hrec32 (x - (mem_read_u64 mem
        ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)).toNat) (by omega)
      rwa [show (mem_read_u64 mem
          ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)).toNat +
          (x - (mem_read_u64 mem
            ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)).toNat) = x by omega]
        at hh
    · have hh := hexpr (x - (mem_read_u64 mem
        ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
          8 * i)).toNat + 8)).toNat) (by omega)
      rwa [show (mem_read_u64 mem
          ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
            8 * i)).toNat + 8)).toNat +
          (x - (mem_read_u64 mem
            ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
              8 * i)).toNat + 8)).toNat) = x by omega] at hh
    · have hh := hspec (x - (mem_read_u64 mem
        ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
          8 * i)).toNat + 24)).toNat) (by omega)
      rwa [show (mem_read_u64 mem
          ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
            8 * i)).toNat + 24)).toNat +
          (x - (mem_read_u64 mem
            ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
              8 * i)).toNat + 24)).toNat) = x by omega] at hh

/-- Reflexivity: a memory agrees with itself on every pinned byte. -/
theorem templatePinned_refl {mem : Nat → UInt8} {addr : Nat} {t : Template} :
    TemplatePinned mem mem addr t :=
  templatePinned_of_pinnedAddr_agree (fun x _ => rfl)

/-- Transitivity: agreement composes — the second hop names its pinned
addresses through the middle memory's pointer words, which the first hop
already agreed on, so both hops pin the same bytes and the equalities
chain componentwise. -/
theorem templatePinned_trans {mem mem2 mem3 : Nat → UInt8} {addr : Nat}
    {t : Template} (h1 : TemplatePinned mem mem2 addr t)
    (h2 : TemplatePinned mem2 mem3 addr t) :
    TemplatePinned mem mem3 addr t := by
  obtain ⟨hs1, hstr1, hint1⟩ := h1
  obtain ⟨hs2, hstr2, hint2⟩ := h2
  have hsa : mem_read_u64 mem2 addr = mem_read_u64 mem addr :=
    mem_read_u64_eq_of_agree (fun k hk => hs1 k (by omega))
  have hia : mem_read_u64 mem2 (addr + 8) = mem_read_u64 mem (addr + 8) :=
    mem_read_u64_eq_of_agree (agree_window hs1 (by omega : 8 + 8 ≤ 24))
  refine ⟨fun k hk => (hs2 k hk).trans (hs1 k hk), ?_, ?_⟩
  · intro i hi
    obtain ⟨hslot1, hrun1⟩ := hstr1 i hi
    obtain ⟨hslot2, hrun2⟩ := hstr2 i hi
    have hslotread : mem_read_u64 mem2
        ((mem_read_u64 mem addr).toNat + 8 * i)
        = mem_read_u64 mem ((mem_read_u64 mem addr).toNat + 8 * i) :=
      mem_read_u64_eq_of_agree hslot1
    rw [hsa] at hslot2 hrun2
    rw [hslotread] at hrun2
    exact ⟨fun k hk => (hslot2 k hk).trans (hslot1 k hk),
           fun k hk => (hrun2 k hk).trans (hrun1 k hk)⟩
  · intro i hi
    obtain ⟨hslot1, hpin1⟩ := hint1 i hi
    obtain ⟨hslot2, hpin2⟩ := hint2 i hi
    rw [hia] at hslot2 hpin2
    obtain ⟨hr1, he1, hsp1⟩ := hpin1
    obtain ⟨hr2, he2, hsp2⟩ := hpin2
    have hrecRead : mem_read_u64 mem2
        ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)
        = mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat + 8 * i) :=
      mem_read_u64_eq_of_agree hslot1
    have hexpRead : mem_read_u64 mem2
        ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
          8 * i)).toNat + 8)
        = mem_read_u64 mem
          ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
            8 * i)).toNat + 8) :=
      mem_read_u64_eq_of_agree (agree_window hr1 (by omega : 8 + 8 ≤ 32))
    have hspecRead : mem_read_u64 mem2
        ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
          8 * i)).toNat + 24)
        = mem_read_u64 mem
          ((mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat +
            8 * i)).toNat + 24) :=
      mem_read_u64_eq_of_agree (agree_window hr1 (by omega : 24 + 8 ≤ 32))
    rw [hrecRead] at hr2 he2 hsp2
    rw [hexpRead] at he2
    rw [hspecRead] at hsp2
    exact ⟨fun k hk => (hslot2 k hk).trans (hslot1 k hk),
           ⟨fun k hk => (hr2 k hk).trans (hr1 k hk),
            fun k hk => (he2 k hk).trans (he1 k hk),
            fun k hk => (hsp2 k hk).trans (hsp1 k hk)⟩⟩

/-- One 8-byte store outside every pinned byte preserves the pinned
agreement: the write touches `[a, a + 8)`, disjoint from the pinned set
by hypothesis (`memw_untouched`, lib/ProofLib.lean). -/
theorem templatePinned_mem_write_u64_outside {mem : Nat → UInt8}
    {addr : Nat} {t : Template} {a : Nat} {v : UInt64}
    (h : ∀ x, TemplatePinnedAddr mem addr t x → x < a ∨ a + 8 ≤ x) :
    TemplatePinned mem (mem_write_u64 mem a v) addr t :=
  templatePinned_of_pinnedAddr_agree
    (fun x hx => memw_untouched mem a x v (h x hx))

/-- The transport corollary a single walked store spends: `TemplateAt`
survives one 8-byte write disjoint from its pinned bytes. -/
theorem templateAt_mem_write_u64_outside {mem : Nat → UInt8} {addr : Nat}
    {t : Template} {a : Nat} {v : UInt64} (hT : TemplateAt mem addr t)
    (h : ∀ x, TemplatePinnedAddr mem addr t x → x < a ∨ a + 8 ≤ x) :
    TemplateAt (mem_write_u64 mem a v) addr t :=
  templatePinned (templatePinned_mem_write_u64_outside h) hT

/-! ## Heap-vs-frame freshness: discharging pinned agreement from a segment
(round 29)

The lemmas above compose pinned agreement over stores whose DISJOINTNESS
from the pinned set is given per store.  What no lemma above states is
where that disjointness comes from: a real argument-setup segment's
stores are FRAME stores (slots in `[lo, hi)` the caller owns), while
the pinned bytes are HEAP bytes (the constructor's `malloc`'d
`Template`, the `strdup`'d runs and the `Interpolation` records).  The
freshness fact is that the two ranges do not meet:

`TemplateHeapFresh mem addr t lo hi` — every pinned byte of this
Template (named through `mem`'s own pointer words, exactly as
`TemplatePinnedAddr` names them) lies OUTSIDE `[lo, hi)`.

With it, disjointness is arithmetic (a pinned byte is `< lo` or `≥ hi`;
a frame store `[a, a + 8) ⊆ [lo, hi)` therefore misses it on the
corresponding side), and agreement composes over a whole segment by
induction (`mem_write_u64_list` are the stores in order).  The
induction's step needs the pinned SET at the intermediate memory to be
the same set of addresses as at the starting memory — that is
`templatePinnedAddr_congr` (the pointer words the set is named through
are themselves pinned bytes, so an agreeing memory names the same
addresses) — after which each store's disjointness against the
intermediate memory is the starting disjointness rewritten along the
congruence, and `templatePinned_trans` chains the hops.

What supplies freshness for a concrete constructor return is the
HEAP-RANGE FIELD (round 30): `TemplateNewBody.heap_range` /
`InterpolationNewBody.heap_range` state, over the arch-neutral
`CallView`, that every pinned byte of the returned allocation lies in
one heap interval lying entirely below the caller's stack pointer at
the call (`hi ≤ V.sp s` — the malloc model: the heap the constructors
allocate from is disjoint from and below the caller's stack span,
whose frame slots all lie at addresses `≥ V.sp s` at the call).  With
`templateHeapFresh_of_heapRange_disjoint` below, that field discharges
`TemplateHeapFresh` for any frame interval starting at or above the
call's `sp` — freshness is then a CONTRACT consequence
(`template_new_heapFresh`), not a per-companion hypothesis.  What
remains the walk's named half is only segment identity: `hEntry`
(entry memory IS the segment folded over the chain's memory) and
`hFrame` (the segment's stores lie in the frame interval), supplied
from a concrete walked argument-setup segment. -/

/-- Every byte `TemplateAt` reads for this Template lies outside the
interval `[lo, hi)`: the heap-vs-frame freshness fact. -/
def TemplateHeapFresh (mem : Nat → UInt8) (addr : Nat) (t : Template)
    (lo hi : Nat) : Prop :=
  ∀ x, TemplatePinnedAddr mem addr t x → x < lo ∨ hi ≤ x

/-- Every pinned byte of this Template lies INSIDE `[lo, hi)`: the
allocation interval the heap-range contract field names (round 30).
The struct, the strings/interpolations arrays the constructor copies,
each `strdup`'d run and each record are all allocation bytes, so one
interval the allocator handed out contains them all. -/
def TemplateHeapRange (mem : Nat → UInt8) (addr : Nat) (t : Template)
    (lo hi : Nat) : Prop :=
  ∀ x, TemplatePinnedAddr mem addr t x → lo ≤ x ∧ x < hi

/-- The interpolation twin of `TemplateHeapRange`. -/
def InterpolationHeapRange (mem : Nat → UInt8) (addr : Nat)
    (i : Interpolation) (lo hi : Nat) : Prop :=
  ∀ x, InterpolationPinnedAddr mem addr i x → lo ≤ x ∧ x < hi

/-- A heap interval disjoint from a frame interval: freshness is
arithmetic.  Every pinned byte is in the heap interval, which lies
wholly below `lo` or wholly at-or-above `hi`, so it misses
`[lo, hi)` on that side. -/
theorem templateHeapFresh_of_heapRange_disjoint {mem : Nat → UInt8}
    {addr : Nat} {t : Template} {loH hiH lo hi : Nat}
    (hR : TemplateHeapRange mem addr t loH hiH)
    (hd : hiH ≤ lo ∨ hi ≤ loH) :
    TemplateHeapFresh mem addr t lo hi := by
  intro x hx
  have hxR := hR x hx
  rcases hd with h | h
  · exact Or.inl (by omega)
  · exact Or.inr (by omega)

/-- The interpolation twin of `templateHeapFresh_of_heapRange_disjoint`
(freshness for one record, over `InterpolationPinnedAddr`). -/
theorem interpolationHeapFresh_of_heapRange_disjoint {mem : Nat → UInt8}
    {addr : Nat} {i : Interpolation} {loH hiH lo hi : Nat}
    (hR : InterpolationHeapRange mem addr i loH hiH)
    (hd : hiH ≤ lo ∨ hi ≤ loH) :
    (∀ x, InterpolationPinnedAddr mem addr i x → x < lo ∨ hi ≤ x) := by
  intro x hx
  have hxR := hR x hx
  rcases hd with h | h
  · exact Or.inl (by omega)
  · exact Or.inr (by omega)

/-- The pinned set of one record does not move under pinned agreement:
the expression/spec pointer words are reads inside the agreed 32 struct
bytes, so both memories name the same runs. -/
theorem interpolationPinnedAddr_congr {mem mem' : Nat → UInt8} {addr : Nat}
    {i : Interpolation} (hP : InterpolationPinned mem mem' addr i) (x : Nat) :
    InterpolationPinnedAddr mem addr i x ↔
      InterpolationPinnedAddr mem' addr i x := by
  obtain ⟨hrec, -, -⟩ := hP
  have he : mem_read_u64 mem' (addr + 8) = mem_read_u64 mem (addr + 8) :=
    mem_read_u64_eq_of_agree (agree_window hrec (by omega : 8 + 8 ≤ 32))
  have hs : mem_read_u64 mem' (addr + 24) = mem_read_u64 mem (addr + 24) :=
    mem_read_u64_eq_of_agree (agree_window hrec (by omega : 24 + 8 ≤ 32))
  simp only [InterpolationPinnedAddr, he, hs]

/-- THE PINNED-SET CONGRUENCE: under `TemplatePinned mem mem'`, the two
memories name the SAME set of pinned addresses.  The struct words
(strings/interpolations pointers) agree by the 24-byte agreement, each
slot word agrees by its 8-byte agreement, and each record's pinned set
agrees by `interpolationPinnedAddr_congr` at the record address both
memories read the same — so a disjointness fact stated over one
memory's pinned set rewrites to the other's.  This is the step a
segment fold spends at every hop. -/
theorem templatePinnedAddr_congr {mem mem' : Nat → UInt8} {addr : Nat}
    {t : Template} (hP : TemplatePinned mem mem' addr t) (x : Nat) :
    TemplatePinnedAddr mem addr t x ↔ TemplatePinnedAddr mem' addr t x := by
  obtain ⟨hstruct, hstrings, hinterps⟩ := hP
  have hsa : mem_read_u64 mem' addr = mem_read_u64 mem addr :=
    mem_read_u64_eq_of_agree (fun k hk => hstruct k (by omega))
  have hia : mem_read_u64 mem' (addr + 8) = mem_read_u64 mem (addr + 8) :=
    mem_read_u64_eq_of_agree (agree_window hstruct (by omega : 8 + 8 ≤ 24))
  constructor
  · intro hx
    unfold TemplatePinnedAddr at hx ⊢
    rcases hx with h | ⟨i, hi, h1, h2⟩ | ⟨i, hi, h1, h2⟩ | ⟨i, hi, h1, h2⟩ |
      ⟨i, hi, hrec⟩
    · exact Or.inl h
    · rw [hsa]; exact Or.inr (Or.inl ⟨i, hi, h1, h2⟩)
    · have hslot : mem_read_u64 mem'
          ((mem_read_u64 mem addr).toNat + 8 * i)
          = mem_read_u64 mem ((mem_read_u64 mem addr).toNat + 8 * i) :=
        mem_read_u64_eq_of_agree (hstrings i hi).1
      refine Or.inr (Or.inr (Or.inl ⟨i, hi, ?_, ?_⟩)) <;>
        rw [hsa, hslot] <;> assumption
    · rw [hia]; exact Or.inr (Or.inr (Or.inr (Or.inl ⟨i, hi, h1, h2⟩)))
    · have hslot : mem_read_u64 mem'
          ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)
          = mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat + 8 * i) :=
        mem_read_u64_eq_of_agree (hinterps i hi).1
      refine Or.inr (Or.inr (Or.inr (Or.inr ⟨i, hi, ?_⟩)))
      rw [hia, hslot]
      exact (interpolationPinnedAddr_congr (hinterps i hi).2 x).mp hrec
  · intro hx
    unfold TemplatePinnedAddr at hx ⊢
    rcases hx with h | ⟨i, hi, h1, h2⟩ | ⟨i, hi, h1, h2⟩ | ⟨i, hi, h1, h2⟩ |
      ⟨i, hi, hrec⟩
    · exact Or.inl h
    · rw [← hsa]; exact Or.inr (Or.inl ⟨i, hi, h1, h2⟩)
    · have hslot : mem_read_u64 mem'
          ((mem_read_u64 mem addr).toNat + 8 * i)
          = mem_read_u64 mem ((mem_read_u64 mem addr).toNat + 8 * i) :=
        mem_read_u64_eq_of_agree (hstrings i hi).1
      refine Or.inr (Or.inr (Or.inl ⟨i, hi, ?_, ?_⟩))
      · rw [hsa, hslot] at h1; exact h1
      · rw [hsa, hslot] at h2; exact h2
    · rw [← hia]; exact Or.inr (Or.inr (Or.inr (Or.inl ⟨i, hi, h1, h2⟩)))
    · have hslot : mem_read_u64 mem'
          ((mem_read_u64 mem (addr + 8)).toNat + 8 * i)
          = mem_read_u64 mem ((mem_read_u64 mem (addr + 8)).toNat + 8 * i) :=
        mem_read_u64_eq_of_agree (hinterps i hi).1
      refine Or.inr (Or.inr (Or.inr (Or.inr ⟨i, hi, ?_⟩)))
      rw [hia, hslot] at hrec
      exact (interpolationPinnedAddr_congr (hinterps i hi).2 x).mpr hrec

/-- A segment of 8-byte stores, folded in order over a starting memory:
the memory a walked argument-setup segment leaves behind, as the
discharge path names it. -/
def mem_write_u64_list (mem : Nat → UInt8) (ws : List (Nat × UInt64)) :
    Nat → UInt8 :=
  ws.foldl (fun m p => mem_write_u64 m p.1 p.2) mem

/-- Pinned agreement composes over a whole segment: if every store in
`ws` is disjoint from the pinned set at the STARTING memory, it is
stored in the pinned agreement at `ws` folded.  Induction over the
list: each hop's disjointness against the intermediate memory is the
starting one rewritten along `templatePinnedAddr_congr` (the pinned
set does not move under agreement), the hop itself is
`templatePinned_mem_write_u64_outside`, and `templatePinned_trans`
chains them. -/
theorem templatePinned_mem_write_u64_list_of_disjoint {mem : Nat → UInt8}
    {addr : Nat} {t : Template} {ws : List (Nat × UInt64)}
    (h : ∀ p ∈ ws, ∀ x, TemplatePinnedAddr mem addr t x →
      x < p.1 ∨ p.1 + 8 ≤ x) :
    TemplatePinned mem (mem_write_u64_list mem ws) addr t := by
  revert h
  induction ws generalizing mem with
  | nil => intro _; exact templatePinned_refl
  | cons p ws ih =>
    intro h
    have hp : ∀ x, TemplatePinnedAddr mem addr t x → x < p.1 ∨ p.1 + 8 ≤ x :=
      h p (by simp)
    have hstep : TemplatePinned mem (mem_write_u64 mem p.1 p.2) addr t :=
      templatePinned_mem_write_u64_outside hp
    have htail : ∀ q ∈ ws, ∀ x,
        TemplatePinnedAddr (mem_write_u64 mem p.1 p.2) addr t x →
        x < q.1 ∨ q.1 + 8 ≤ x := by
      intro q hq x hx
      exact h q (List.mem_cons_of_mem p hq) x
        ((templatePinnedAddr_congr hstep x).mpr hx)
    have hrest := ih htail
    show TemplatePinned mem
      (mem_write_u64_list (mem_write_u64 mem p.1 p.2) ws) addr t
    exact templatePinned_trans hstep hrest

/-- The frame-segment discharge: pinned agreement over a segment whose
stores all lie in the frame interval `[lo, hi)`, GIVEN the
heap-vs-frame freshness fact (`TemplateHeapFresh`) for the starting
memory.  Per-store disjointness is the freshness disjunction against
the store's frame bounds, by arithmetic. -/
theorem templatePinned_mem_write_u64_list_of_heapFresh
    {mem : Nat → UInt8} {addr : Nat} {t : Template} {lo hi : Nat}
    {ws : List (Nat × UInt64)}
    (hFresh : TemplateHeapFresh mem addr t lo hi)
    (hFrame : ∀ p ∈ ws, lo ≤ p.1 ∧ p.1 + 8 ≤ hi) :
    TemplatePinned mem (mem_write_u64_list mem ws) addr t :=
  templatePinned_mem_write_u64_list_of_disjoint (fun p hp x hx => by
    have hf := hFrame p hp
    rcases hFresh x hx with h | h
    · exact Or.inl (by omega)
    · exact Or.inr (by omega))

/-- The transport corollary a walked frame segment spends: `TemplateAt`
survives every store of a frame segment, given heap-vs-frame
freshness at the starting memory. -/
theorem templateAt_mem_write_u64_list_of_heapFresh {mem : Nat → UInt8}
    {addr : Nat} {t : Template} {lo hi : Nat} {ws : List (Nat × UInt64)}
    (hT : TemplateAt mem addr t)
    (hFresh : TemplateHeapFresh mem addr t lo hi)
    (hFrame : ∀ p ∈ ws, lo ≤ p.1 ∧ p.1 + 8 ≤ hi) :
    TemplateAt (mem_write_u64_list mem ws) addr t :=
  templatePinned
    (templatePinned_mem_write_u64_list_of_heapFresh hFresh hFrame) hT

/-- The register-level view a constructor contract reads, for one architecture:
    the memory, the `i`-th integer ARGUMENT word (in the ABI's order: AAPCS64
    `x0..x3`, System V `rdi, rsi, rdx, rcx`), and the integer RESULT word
    (`x0`, `rax`).  The constructor contracts below are stated ONCE over a view
    and instantiated per architecture: `arm64CallView` here, `x86CallView` in
    lib/X86.lean.  Only WHICH register carries each word differs between the
    two; the memory facts a constructor is held to do not. -/
structure CallView (σ : Type) where
  mem : σ → Nat → UInt8
  arg : σ → Nat → UInt64
  ret : σ → UInt64
  /-- The stack pointer as a `Nat` (round 30): the heap-range fields
  below are stated against it — the caller's frame slots lie at or
  above the call's stack pointer, so an allocation interval wholly
  below it is disjoint from every frame store. -/
  sp : σ → Nat

def arm64CallView : CallView Arm64State where
  mem s := s.mem
  arg s i := match i with
    | 0 => s.x0 | 1 => s.x1 | 2 => s.x2 | 3 => s.x3 | _ => 0
  ret s := s.x0
  sp s := s.sp.toNat

/-- The memory side of `mojo_interpolation_new`, over any `CallView`: the four
    argument words, the two runs the callee reads, and the record it returns at
    the result word.  The return-address facts are NOT here: where the return
    address lives is part of each ABI, so `CtorReturn` (arm64) and
    `CtorReturnX86` (x86-64) carry them. -/
structure InterpolationNewBody {σ : Type} (V : CallView σ) (s s' : σ)
    (value : UInt64) (expr_addr spec_addr : Nat) (i : Interpolation) : Prop where
  arg_value : V.arg s 0 = value
  arg_expression : (V.arg s 1).toNat = expr_addr
  arg_conversion : V.arg s 2 = UInt64.ofNat (conversionByte i.conversion).toNat
  arg_format_spec : (V.arg s 3).toNat = spec_addr
  in_expression : cstringBytes_at (V.mem s) expr_addr (utf8Bytes i.expression)
  in_format_spec : cstringBytes_at (V.mem s) spec_addr (utf8Bytes i.format_spec)
  res : InterpolationAt (V.mem s') (V.ret s').toNat i
  /-- Heap-range field (round 30): the returned record's pinned bytes
  (struct and both `strdup`'d runs) lie in one heap interval wholly
  below the caller's stack pointer at the call — the malloc model
  stated once, from which `TemplateHeapFresh` for a frame interval
  at-or-above `V.sp s` is arithmetic. -/
  heap_range : ∃ lo hi, InterpolationHeapRange (V.mem s') (V.ret s').toNat
    i lo hi ∧ hi ≤ V.sp s

/-- The memory side of `mojo_template_new`, over any `CallView`: the strings-pointer
    array, the interpolations-pointer array and the count (the argument words), the
    callee's reads of both arrays, and the `Template` it returns at the result
    word.  As `InterpolationNewBody`, the return-address facts are the ABI's own. -/
structure TemplateNewBody {σ : Type} (V : CallView σ) (s s' : σ)
    (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation) : Prop where
  arg_strings : (V.arg s 0).toNat = strs_addr
  arg_interps : (V.arg s 1).toNat = interps_addr
  arg_count : V.arg s 2 = UInt64.ofNat interps.length
  arg_strings_ok : ∀ i ≤ interps.length,
      ∃ p : UInt64, mem_read_u64 (V.mem s) (strs_addr + 8 * i) = p ∧
        cstringBytes_at (V.mem s) p.toNat (utf8Bytes (strs.getD i ""))
  arg_interps_ok : ∀ i < interps.length,
      InterpolationAt (V.mem s)
        ((mem_read_u64 (V.mem s) (interps_addr + 8 * i)).toNat)
        (interps.getD i (mojo_interpolation_new 0 "" Conversion.none ""))
  res : TemplateAt (V.mem s') (V.ret s').toNat (mojo_template_new strs interps)
  /-- Heap-range field (round 30): the returned Template's pinned
  bytes (struct, copied arrays, every run and record) lie in one
  heap interval wholly below the caller's stack pointer at the
  call — the malloc model stated once, from which
  `TemplateHeapFresh` for a frame interval at-or-above `V.sp s` is
  arithmetic (`template_new_heapFresh`). -/
  heap_range : ∃ lo hi, TemplateHeapRange (V.mem s') (V.ret s').toNat
    (mojo_template_new strs interps) lo hi ∧ hi ≤ V.sp s

/-- What returning from an ALLOCATING extern constructor means for the
    caller's state: the callee-saved registers, `sp` and the return address
    are as the caller left them — but memory is NOT, because the constructor
    mallocs the struct it returns.  `ExternReturn` above adds `mem_same`,
    which is the non-allocating callee's fact and is FALSE of these two. -/
structure CtorReturn (s s' : Arm64State) : Prop where
  pc_ret : s'.pc = s.x30.toNat
  sp_same : s'.sp = s.sp
  x19_same : s'.x19 = s.x19
  x20_same : s'.x20 = s.x20
  x29_same : s'.x29 = s.x29

/-- The `mojo_interpolation_new` contract as a HYPOTHESIS (never an axiom,
    never a `sorry`): `s` is the state at the callee's entry (after the
    `BL`), `s'` the state at its return.  The caller hands the field's value
    word (`x0`), the interned expression text (`x1`), the conversion byte
    (`x2`) and the interned format spec (`x3`); the callee returns a fresh
    `InterpolationAt` record whose two runs are `strdup` copies of the texts
    (so the record's pointers are NOT `expr_addr`/`spec_addr` — the
    existential witnesses in `InterpolationAt` are for that reason), holding
    the conversion byte the model's `Conversion` denotes. -/
structure InterpolationNewReturns (s s' : Arm64State) (value : UInt64)
    (expr_addr spec_addr : Nat) (i : Interpolation) : Prop
    extends InterpolationNewBody arm64CallView s s' value expr_addr spec_addr i where
  ret : CtorReturn s s'

/-- The `mojo_template_new` contract as a HYPOTHESIS: the caller hands the
    strings-pointer array (`x0`), the interpolations-pointer array (`x1`) and
    the count (`x2`); the caller's arrays hold, respectively, the `count + 1`
    interned literal runs and `count` `InterpolationAt` records (the prior
    constructor calls' returns).  The callee returns a fresh Template whose
    strings are `strdup` copies and whose interpolation slots are the SAME
    pointers — `res` states it as `TemplateAt` over the model's own
    constructor applied to the two lists. -/
structure TemplateNewReturns (s s' : Arm64State)
    (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation) : Prop
    extends TemplateNewBody arm64CallView s s' strs_addr interps_addr strs interps where
  ret : CtorReturn s s'

/-- The contract's consequence, in the `strlen_returns_len` shape: a return
    from `mojo_interpolation_new` leaves an `InterpolationAt` record at the
    returned word, for the model's own constructor applied to the arguments. -/
theorem interpolation_new_returns (s s' : Arm64State) (value : UInt64)
    (expr_addr spec_addr : Nat) (i : Interpolation)
    (h : InterpolationNewReturns s s' value expr_addr spec_addr i) :
    InterpolationAt s'.mem s'.x0.toNat i := h.res

/-- The contract's consequence, in the `strlen_returns_len` shape: a return
    from `mojo_template_new` leaves a `TemplateAt` struct at the returned
    word, for the model's own constructor applied to the two lists. -/
theorem template_new_returns (s s' : Arm64State)
    (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation)
    (h : TemplateNewReturns s s' strs_addr interps_addr strs interps) :
    TemplateAt s'.mem s'.x0.toNat (mojo_template_new strs interps) := h.res

/-- The heap-range field's consequence (round 30): a return from
`mojo_interpolation_new` leaves its record's pinned bytes inside one
heap interval below the call's stack pointer. -/
theorem interpolation_new_heap_range (s s' : Arm64State) (value : UInt64)
    (expr_addr spec_addr : Nat) (i : Interpolation)
    (h : InterpolationNewReturns s s' value expr_addr spec_addr i) :
    ∃ lo hi, InterpolationHeapRange s'.mem s'.x0.toNat i lo hi ∧
      hi ≤ s.sp.toNat :=
  h.heap_range

/-- The heap-range field's consequence (round 30): a return from
`mojo_template_new` leaves the Template's pinned bytes inside one
heap interval below the call's stack pointer. -/
theorem template_new_heap_range (s s' : Arm64State)
    (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation)
    (h : TemplateNewReturns s s' strs_addr interps_addr strs interps) :
    ∃ lo hi, TemplateHeapRange s'.mem s'.x0.toNat
      (mojo_template_new strs interps) lo hi ∧ hi ≤ s.sp.toNat :=
  h.heap_range

/-- THE DISCHARGE (round 30): freshness from the contract field.  A
frame interval starting at or above the constructor call's stack
pointer is disjoint from the returned Template's heap interval, so
every pinned byte lies below the frame interval —
`TemplateHeapFresh` with no per-byte premise.  This is the fact the
generated `_supplies_*` companions cite (there stated over abstract
`mem`/`w`/`sp` binders, instantiated with a chain hypothesis's
`heap_range` at `template_new_heap_range`'s shape). -/
theorem template_new_heapFresh (s s' : Arm64State)
    (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation)
    (h : TemplateNewReturns s s' strs_addr interps_addr strs interps)
    {lo hi : Nat} (hlo : s.sp.toNat ≤ lo) :
    TemplateHeapFresh s'.mem s'.x0.toNat
      (mojo_template_new strs interps) lo hi := by
  obtain ⟨loH, hiH, hR, hbelow⟩ := h.heap_range
  have hbelow' : hiH ≤ s.sp.toNat := hbelow
  exact templateHeapFresh_of_heapRange_disjoint hR (Or.inl (by omega))

/-- THE CHAIN DISCHARGE (round 31), arch-neutral over `CallView`: the
returned Template's `TemplateAt` at the ENTRY memory, from the chain
hypothesis itself.  GIVEN a `TemplateNewBody` return (the body of the
constructor chain theorem's `h_T` hypothesis — instantiate with
`h_T.toTemplateNewBody` at the chain's call/returned states, with
`strs`/`interps` the chain's own lists), the segment identity
(`memEntry` IS the argument-setup segment `ws` folded over the
returned memory) and the frame interval (`hFrame`, every store in
`ws` inside `[lo, hi)` with `lo` at-or-above the call's stack
pointer), THEN `TemplateAt` at the entry memory and the returned
word.  Freshness is the contract's own `heap_range` field — no
`hHeap`/`hFresh` premise remains; segment identity and the frame
interval are the walk's named hypotheses, stated, not smuggled. -/
theorem templateNewBody_templateAt_entry {σ : Type} (V : CallView σ)
    (s s' : σ) (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation)
    (h : TemplateNewBody V s s' strs_addr interps_addr strs interps)
    {memEntry : Nat → UInt8} {lo hi : Nat} {ws : List (Nat × UInt64)}
    (hEntry : memEntry = mem_write_u64_list (V.mem s') ws)
    (hFrame : ∀ p ∈ ws, lo ≤ p.1 ∧ p.1 + 8 ≤ hi)
    (hsp : V.sp s ≤ lo) :
    TemplateAt memEntry (V.ret s').toNat (mojo_template_new strs interps) := by
  obtain ⟨loH, hiH, hR, hbelow⟩ := h.heap_range
  have hFresh : TemplateHeapFresh (V.mem s') (V.ret s').toNat
      (mojo_template_new strs interps) lo hi :=
    templateHeapFresh_of_heapRange_disjoint hR (Or.inl (by omega))
  rw [hEntry]
  exact templateAt_mem_write_u64_list_of_heapFresh h.res hFresh hFrame

/-- The chain discharge on arm64 (round 31): `templateNewBody_templateAt_entry`
at `arm64CallView`, taking the chain hypothesis itself
(`TemplateNewReturns`, whose parent is the `TemplateNewBody` above) —
the form a caller holding the chain theorem's `h_T` instantiates
directly, with no `hHeap` premise: the contract field is consumed
inside.  Segment identity (`hEntry`/`hFrame`) remains named. -/
theorem template_new_templateAt_entry (s s' : Arm64State)
    (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation)
    (h : TemplateNewReturns s s' strs_addr interps_addr strs interps)
    {memEntry : Nat → UInt8} {lo hi : Nat} {ws : List (Nat × UInt64)}
    (hEntry : memEntry = mem_write_u64_list s'.mem ws)
    (hFrame : ∀ p ∈ ws, lo ≤ p.1 ∧ p.1 + 8 ≤ hi)
    (hsp : s.sp.toNat ≤ lo) :
    TemplateAt memEntry s'.x0.toNat (mojo_template_new strs interps) :=
  templateNewBody_templateAt_entry arm64CallView s s' strs_addr interps_addr
    strs interps h.toTemplateNewBody hEntry hFrame hsp

/-- The WALKED-segment discharge (round 32): segment identity supplied
by construction instead of carried as hypotheses.  The entry memory IS
the segment `ws` folded over the returned memory (so `hEntry` is
`rfl` — no `memEntry` binder), the frame interval IS
`[V.sp s, V.sp s + frameSize)` (so `hsp` is `le_refl` — no `lo`/`hi`
binders), and the one remaining premise is the shape a walked segment
actually emits: every store's address is the call's stack pointer plus
a frame offset within the frame (`hStores` — the `STR` offsets a walk
reads out of its block runs).  Freshness is discharged inside from
the contract's own `heap_range` field, as in
`templateNewBody_templateAt_entry`. -/
theorem templateNewBody_templateAt_walked {σ : Type} (V : CallView σ)
    (s s' : σ) (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation)
    (h : TemplateNewBody V s s' strs_addr interps_addr strs interps)
    {ws : List (Nat × UInt64)} {frameSize : Nat}
    (hStores : ∀ p ∈ ws, ∃ k, p.1 = V.sp s + k ∧ k + 8 ≤ frameSize) :
    TemplateAt (mem_write_u64_list (V.mem s') ws) (V.ret s').toNat
      (mojo_template_new strs interps) :=
  templateNewBody_templateAt_entry V s s' strs_addr interps_addr strs
    interps h (memEntry := mem_write_u64_list (V.mem s') ws)
    (lo := V.sp s) (hi := V.sp s + frameSize) (ws := ws) rfl
    (fun p hp => by
      obtain ⟨k, hk, hk8⟩ := hStores p hp
      refine ⟨by omega, by omega⟩)
    (Nat.le_refl _)

/-- The walked-segment discharge on arm64 (round 32):
`templateNewBody_templateAt_walked` at `arm64CallView`, taking the
chain hypothesis itself (`TemplateNewReturns`) — segment identity
(`hEntry`/`hFrame`/`hsp`) supplied by construction; the per-store
sp-relative shape is the walk's remaining premise. -/
theorem template_new_templateAt_walked (s s' : Arm64State)
    (strs_addr interps_addr : Nat)
    (strs : List String) (interps : List Interpolation)
    (h : TemplateNewReturns s s' strs_addr interps_addr strs interps)
    {ws : List (Nat × UInt64)} {frameSize : Nat}
    (hStores : ∀ p ∈ ws, ∃ k, p.1 = s.sp.toNat + k ∧ k + 8 ≤ frameSize) :
    TemplateAt (mem_write_u64_list s'.mem ws) s'.x0.toNat
      (mojo_template_new strs interps) :=
  templateNewBody_templateAt_walked arm64CallView s s' strs_addr
    interps_addr strs interps h.toTemplateNewBody hStores

/-- The text an interpolation's `conversion` renders as, in the helper's
    own spelling: CPython's `Interpolation.conversion` is `None` or the
    one-character string, and `mojo_interpolation_conversion_str` answers
    the literal `None` or a one-character `char *`.  The readback theorems
    state the struct BYTE (`conversionByte`); this is the text the helper
    hands back for that byte. -/
def conversionText (c : Conversion) : String :=
  match c with
  | Conversion.none => "None"
  | Conversion.repr => "r"
  | Conversion.str => "s"
  | Conversion.ascii => "a"

/-- The memory side of `mojo_interpolation_conversion_str`, over any
    `CallView`: the argument word is the interpolation record's address,
    the record at that address in the caller's memory is the model's
    interpolation, and the result word points at the conversion's text
    run in the callee's memory.  The helper allocates nothing (it answers
    an immortal literal or the one-character table), so there is no
    return-shape field: the result fact is the whole contract. -/
structure ConversionStrBody {σ : Type} (V : CallView σ) (s s' : σ)
    (rec : Nat) (i : Interpolation) : Prop where
  arg_record : (V.arg s 0).toNat = rec
  in_record : InterpolationAt (V.mem s) rec i
  res : cstringBytes_at (V.mem s') (V.ret s').toNat
    (utf8Bytes (conversionText i.conversion))

/-- The `mojo_interpolation_conversion_str` contract as a HYPOTHESIS, in
    the constructor contracts' shape: the caller hands the record pointer
    (`x0` on AAPCS64), the record there is the model's interpolation, and
    the returned word points at its conversion text. -/
structure ConversionStrReturns (s s' : Arm64State) (rec : Nat)
    (i : Interpolation) : Prop
    extends ConversionStrBody arm64CallView s s' rec i

/-- The contract's consequence: a return from
    `mojo_interpolation_conversion_str` leaves the conversion text run at
    the returned word, for the interpolation the caller handed it. -/
theorem conversion_str_returns (s s' : Arm64State) (rec : Nat)
    (i : Interpolation)
    (h : ConversionStrReturns s s' rec i) :
    cstringBytes_at s'.mem s'.x0.toNat
      (utf8Bytes (conversionText i.conversion)) := h.res
