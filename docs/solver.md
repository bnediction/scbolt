# Solver Implementation

This document records the implementation and control flow of scBOLT's solver
orchestration for contributors. The public solver interface and configuration
guidance live in [`man/solver.md`](../man/solver.md).

**Status:** domain continuation is implemented experimentally. This document
describes its current contract and rationale, but transition policies may still
be adjusted after validation on larger case studies.

## Scope

Before Boolean network enumeration, scBOLT reduces a prior regulatory domain
to a set of components compatible with the user-defined dynamical constraints.
This gene-selection procedure is expressed as a sequence of BoNesis
optimization problems solved with Clingo.

Let:

- `G` be the complete regulatory domain;
- `D` be the candidate subdomain used by one solver instance, with `D` a
  subgraph of `G`;
- `C` be the active set of dynamical constraints;
- `q` be the maximum number of clauses allowed in each Boolean update
  function;
- `W` be a structural witness containing a satisfiable set of nodes, clauses,
  and constants.

Node selection first prioritizes user-defined important nodes and then
maximizes the total number of satisfiable nodes. Mandatory nodes must occur in
every admissible solution. Important and mandatory nodes are included in every
candidate domain considered by domain continuation.

Three complementary strategies control the complexity of this optimization:

1. staged constraint enforcement;
2. clause continuation through successive clause-bound expansion;
3. domain continuation through adaptive witness acquisition and
   witness-guided domain expansion.

The strategies act on different axes. Staged constraint enforcement changes
`C`, clause continuation increases `q`, and domain continuation changes `D`,
first to acquire a structural witness `W` and then to expand it towards the
complete domain `G`.

## Solver Outcomes

Every bounded solver attempt must preserve the distinction between `SAT`,
`UNSAT`, and `UNKNOWN`.

### `SAT`

`SAT` means that Clingo found at least one witness for the exact combination of
constraints, clause bound, and domain being tested.

For an optimization problem, `SAT` does not imply that the witness is globally
optimal. A witness interrupted by a patience limit, a total timeout, or the
user is a partial solution unless Clingo has certified optimality.

### `UNSAT`

`UNSAT` means that Clingo completed the search and proved that no witness exists
for the exact problem:

```text
(constraints=C, max clauses=q, domain=D)
```

This is a solver result, not a failure to obtain a result. Its scope must not be
extended beyond the problem that was actually proved unsatisfiable:

- `UNSAT` on a subdomain does not imply `UNSAT` on the complete domain because
  additional nodes and interactions may restore satisfiability;
- `UNSAT` at clause bound `q` does not imply `UNSAT` at a larger clause bound
  because additional clauses increase the expressiveness of Boolean functions;
- `UNSAT` under the complete specification does not describe a relaxed
  problem from which some constraints were removed.

### `UNKNOWN`

`UNKNOWN` means that no witness and no proof of unsatisfiability were obtained
within the allocated search budget. Typical causes include:

- `domain-wave-patience` expiration;
- `clause-bound-patience` expiration before any witness;
- the stage-wide timeout;
- user interruption;
- an explicit solver interruption;
- an internal solver-capacity limit reached while grounding the ASP program.

`UNKNOWN` must never be reported or interpreted as `UNSAT`. It indicates a
computational bottleneck rather than a logical conclusion.

## Staged Constraint Enforcement

Formal synthesis requires all active constraints to be satisfied
simultaneously. Large regulatory domains combined with expensive dynamical
properties can therefore produce difficult optimization problems. scBOLT
introduces constraint classes progressively so that early stages can remove
incompatible or dynamically uninformative components before the complete
constraint set is solved.

The constraint hierarchy is:

1. **Soft constraints:** configuration equality and inequality, reachability,
   and attractor-related properties that do not require the intermediate or
   hard predicates below.
2. **Intermediate constraints:** non-reachability and final non-reachability
   properties.
3. **Hard constraints:** universal properties such as constraints over all
   fixed points or the reachability of all relevant attractors.

The available selection modules are listed below; their execution order is
determined by `strong-constants-scope`.

| Module | Active constraint level | Purpose |
| --- | --- | --- |
| `max-nodes-soft` | soft | Maximize satisfiable nodes under the least expensive constraint set. |
| `max-consts` | configured | Identify strong constants under the selected scope and retain components contributing dynamical variability. |
| `max-nodes-relaxed` | soft + intermediate | Introduce non-reachability constraints, or forward the preceding solution when none exist. |
| `max-nodes-seed` | complete | Introduce hard constraints, or forward the preceding solution and witness when none exist. |
| `max-nodes-lock` | complete | Improve a witness computed by `SEED` within the preceding domain, or forward the `SEED` output unchanged. |

`RELAXED` combines the soft and intermediate constraints. It is relaxed only
relative to the complete specification because hard constraints are not yet
enforced.

Ordinary non-reachability certificates use up to one refinement iteration per
domain node by default. The optional shared `bounded-nonreach` parameter can replace
this complete bound with a fixed positive number for `RELAXED`, `SEED`, `LOCK`,
and final Boolean-network inference. It does not bound biological transition
paths. Final non-reachability constraints, whose target is a fixed point or an
attractor, remain bounded internally to one iteration.

The procedure is a domain-reduction heuristic. Selecting one admissible optimum
at an intermediate stage is not formally equivalent to solving all constraints
simultaneously because tied intermediate solutions may retain different node
sets. The staged procedure nevertheless avoids exposing the most expensive
constraints to the complete initial domain.

Strong constancy is an existential property evaluated under the constraints
active at the selected stage. Consequently, changing its scope can change which
components are eliminated. `strong-constants-scope` controls the position of
the single `max-consts` pass:

| Scope | Selection order |
| --- | --- |
| `soft` | `max-nodes-soft` -> `max-consts` -> `max-nodes-relaxed` -> `max-nodes-seed` -> `max-nodes-lock` |
| `relaxed` | `max-nodes-soft` -> `max-nodes-relaxed` -> `max-consts` -> `max-nodes-seed` -> `max-nodes-lock` |
| `full` | `max-nodes-soft` -> `max-nodes-relaxed` -> `max-nodes-seed` -> `max-nodes-lock` -> `max-consts` |
| `none` | `max-nodes-soft` -> `max-nodes-relaxed` -> `max-nodes-seed` -> `max-nodes-lock` |

The default `soft` scope preserves the early elimination used to improve
tractability. `relaxed` places elimination after `max-nodes-relaxed`, so
intermediate constraints are included when present. `full` evaluates strong
constancy with the complete specification and is translated internally to
BoNesis mode `hard`. `none` disables only strong-constant optimization and
elimination; all node-selection stages still run.

The `full` scope evaluates strong constancy under the complete specification but
does not by itself establish a global lexicographic optimum. Even when the
preceding node-count optimum is globally certified, strong-constant optimization
remains conditional on the particular node-optimal domain retained, unless tied
domains are optimized jointly. After a `SEED` or `LOCK` timeout, it is instead
conditional on the potentially partial retained domain. A timeout never moves
`max-consts` to an earlier scope: any retained partial result was evaluated under
the requested constraint scope.

The optional `forbidden-nodes` specification excludes components before the
`SOFT` stage. These components are removed from both the macrostate table and
the initial regulatory domain. Because every later selection stage operates on
the domain retained by its predecessor, the exclusion is applied only once and
forbidden components cannot be reintroduced downstream.

Structural witnesses follow the active constraint level rather than a fixed
module name. A stage that introduces constraints computes a witness for its new
problem. A stage that introduces no constraints forwards the previous solution
and witness without solving. `max-consts` uses its input witness only as a
solver heuristic and emits a new witness for its filtered domain. The status
and coverage of a forwarded partial solution are preserved. Its sidecar also
records the immediate source so that a later `LOCK` stage can distinguish a
witness computed by `SEED` from one merely forwarded by it.

| Intermediate constraints | Hard constraints | `RELAXED` action | `SEED` action |
| --- | --- | --- | --- |
| absent | absent | Forward the input solution and witness. | Forward the immediate predecessor's solution and witness. |
| present | absent | Compute a new solution and witness. | Forward the immediate predecessor's solution and witness. |
| absent | present | Forward the input solution and witness. | Compute a new solution and witness. |
| present | present | Compute a new solution and witness. | Compute a new solution and witness. |

The immediate predecessor of `SEED` may be `max-consts` when
`strong-constants-scope` is `relaxed`. Forwarding describes the action rather
than the presence of a non-empty witness: an empty input witness remains empty.

An input witness is never copied unchanged through `max-consts`, because
strong-constant selection changes the regulatory domain. The post-consts
witness is used by the next stage. A witness received by `SEED` is likewise
never treated as already feasible after hard constraints are introduced.

The `seed` and `lock` stages retain distinct roles. `max-nodes-seed` may return
a partial bounded-time solution after introducing hard constraints. In this
case, `max-nodes-lock` makes the selected nodes mandatory and tries to improve
coverage within the complete `SEED` input domain. It first stores the incoming
solution and witness as its fallback; a new `LOCK` result replaces them, while
interruption or absence of improvement retains them.

When no hard constraints are introduced, `SEED` forwards its immediate
predecessor's solution and witness. `LOCK` then forwards the `SEED` outputs too,
without starting another solve. This remains true when the predecessor's
solution is partial: its `comps.txt` is the authoritative downstream domain, so
omitted nodes are never reintroduced by `SEED` or `LOCK`. Improving that partial
reduction requires rerunning the stage that produced it with a different budget
or solver policy.

## Clause Continuation: Successive Clause-Bound Expansion

The number of clauses allowed in each Boolean update function strongly affects
the size of the ASP search space. Clause continuation replaces one direct solve
at `max-clauses` with a sequence of increasingly expressive problems:

DNF canonicalization is an internal solver policy, not a user parameter.
Gene-selection stages disable it to avoid additional normalization constraints
during optimization. Final Boolean network inference enables it to reduce
clause-order symmetries and directly subsumed terms in enumerated
representations. This policy changes the search representation, not the
biological constraints.

```text
q=1 -> q=2 -> ... -> q=max_clauses
```

Each satisfiable stage writes a structural witness. The witness is passed to the
next clause bound as a soft Clingo heuristic, not as a hard restriction. The
next stage may therefore improve or replace the previous structure.

When `LOCK` reuses a `SEED`-computed witness requiring more than one clause, clause
continuation starts at the smallest compatible bound instead of returning to
`q=1`.

Intermediate clause bounds use a patience limit measuring time since the most
recent objective improvement. Every improved solution resets this patience.
The target bound `max-clauses` disables clause patience. An ordinary stage-level
solve then terminates only after certified optimality, the stage-wide timeout,
or user interruption. Domain-continuation portfolios remain governed by their
separate wave-patience and terminal-refinement policy.

The transition policy at an intermediate clause bound is:

- `SAT`: preserve the best witness and continue with the next bound;
- `UNSAT`: continue immediately because a larger clause bound may restore
  satisfiability;
- `UNKNOWN`: preserve any witness already found, then continue when the
  clause-continuation patience expires;
- theoretical maximum reached: stop the selection stage because no larger
  clause bound can improve node coverage.

A Clingo optimum certified at an intermediate bound is optimal only for that
bound. Unless it reaches the theoretical maximum objective, clause continuation
still advances because a more expressive update function may retain additional
nodes.

When clause continuation is enabled and optimization settings are not
explicitly overridden, scBOLT uses an anytime-oriented Clingo mode and
branch-and-bound strategy suitable for producing intermediate witnesses.
Explicit `clingo-mode-<stage>` and
`clingo-strategy-<stage>` values govern clause bounds and every initial domain
wave. If domain expansion reaches the clause-bound patience under a strategy
other than `bb,lin`, scBOLT retains its best domain and witness, resets that
patience once, and resumes the same clause bound with `opt` and `bb,lin`. A
second expiration advances to the next clause bound. Domain continuation also
has one terminal refinement exception described below: after an uncertified
complete-domain wave run under another strategy, scBOLT uses `opt` with
`bb,lin` for one additional solver portfolio initialized from the best retained
witness. A wave already using `bb,lin`, or an explicit `ignore` mode, disables
this additional refinement.

Clause continuation is available for `SOFT`, `RELAXED`, `SEED`, and `LOCK` node
selection stages. It does not apply to `max-consts`.

It is enabled by default for `RELAXED`, `SEED`, and `LOCK`, and disabled by
default for `SOFT`.

## Domain Continuation: Adaptive Witness Acquisition and Witness-Guided Expansion

Domain continuation addresses a different bottleneck: a complete regulatory
domain may be too large for Clingo to find or improve a witness directly, even
when a satisfiable subdomain would provide an effective warm start. Its full
control flow also includes complete-domain exploration and optional terminal
refinement.

Domain continuation has up to four phases:

1. **First-witness portfolio:** while no witness is available, scBOLT launches
   single-job Clingo instances over different candidate subdomains.
2. **Witness-guided expansion:** after selecting a witness, scBOLT evaluates
   parallel waves of larger candidate domains and reuses the best structural
   witness as a warm start until the complete domain is reached.
3. **Complete-domain exploration:** independent Clingo instances receive the
   same retained witness and explore complementary deterministic search paths
   with the user-selected optimization strategy.
4. **Terminal refinement:** when that portfolio does not certify the optimum
   and used another strategy, a complete-domain portfolio resumes from its best
   witness using `opt` with `bb,lin` and complementary deterministic search
   profiles.

Stages that must solve without an initial witness can enter all four phases.
When `LOCK` receives a structural witness computed by `SEED`, it skips the
first-witness portfolio and enters directly into witness-guided expansion. A
witness merely forwarded by `SEED`, or an absent witness, makes `LOCK` forward
the node solution without starting a solver.

```text
no witness -> acquisition portfolio -> witness on D0
           -> expansion wave -> selected D1
           -> expansion wave -> selected D2 -> ...
           -> complete-domain portfolio with the selected strategy
              -> certified optimum, or optional bb,lin refinement on G
```

Every candidate contains all important and mandatory nodes. The remaining
nodes follow deterministic, seed-dependent priority orders. scBOLT fills the
available worker slots with distinct candidate domains whenever enough domain
compositions exist.

If the number of distinct candidate domains is smaller than `jobs`, scBOLT
reuses those domains only for the remaining worker slots. The first worker on a
domain follows the ordinary search profile. Workers forced to share a domain
retain the same mode, optimization strategy, constraints, objective and
structural-witness heuristic, but use distinct deterministic Clingo seeds,
random signs and a small random-decision frequency. At the complete-domain
boundary only one node composition exists, so this solver-profile diversity
fills the complete portfolio without changing the admissible solutions.

Within one acquisition wave, all candidates have the same size and contain the
required nodes:

```text
required nodes <= Di <= G
```

Whenever enough compositions exist, candidates use different deterministic
node orders and therefore test alternative domains at that size. If fewer
compositions exist than worker slots, repeated domains instead use the
deterministic solver profiles described above. An `UNSAT` result applies only
to the exact candidate domain that was solved. When every distinct candidate
domain in a wave is
`UNSAT`, scBOLT increases the target size and generates another deterministic
wave; this is a scheduling decision, not a proof that every domain of the
smaller size is unsatisfiable.

Before the first witness is found, domain size is adapted according to the
solver outcome rather than following a fixed increasing schedule:

| Outcome | Domain-continuation action |
| --- | --- |
| `SAT` | Make the first successful candidate the wave leader, let newly competitive candidates join its objective frontier, and retain the best candidate for witness-guided expansion. |
| `UNSAT` | Increase the domain because the tested subdomain lacks a satisfiable structure. |
| `UNKNOWN` | Reduce or change the domain because the current search encountered a computational bottleneck. |

The largest size at which a complete tested wave is `UNSAT` forms a scheduling
lower bound. The smallest size returning `UNKNOWN` forms a heuristic upper
bound on tractable search size. A subsequent wave is chosen between these
bounds. Neither size is a logical statement about untested domain
compositions, and solver runtime is not guaranteed to vary monotonically with
domain size.

The first acquisition wave starts halfway between the required-node domain and
the complete domain. A wave containing only `UNSAT` candidates moves the next
target halfway toward the complete domain. A wave containing `UNKNOWN`
candidates moves the target halfway toward the remaining smaller interval.
At an unresolved boundary, scBOLT first changes deterministic candidate
compositions at the same size within the refresh budget. It then reduces the
target size when possible, or tries the one-time `opt` and `bb,lin` fallback at
the minimum boundary before declaring continuation exhausted for that clause
bound.

Portfolio workers use one Clingo thread each. Finding the first satisfiable
witness does not terminate the acquisition wave. The first witness becomes the
wave leader, and the remaining workers continue searching for a better
objective until the shared wave patience expires or every worker finishes.

Every acquisition and expansion wave owns one shared patience clock. The clock
is inactive during the initial grounding and starts for its full configured
duration when the first candidate enters solving. Each later candidate entering
solving guarantees that at least 40% of the configured patience remains. The
inherited solution establishes the initial best objective. A
witness whose lexicographic objective `(important nodes, total nodes)` is
strictly better than the current leader resets the full configured patience. A
different candidate reaching the current leader objective for the first time
joins the objective frontier and provides the same proportional guarantee. The
grace is the configured patience divided by 2.5: two minutes for a five-minute
wave and four minutes for a ten-minute wave. These operations never shorten a
longer remaining delay. Repeated equal objectives from a candidate already on
the frontier, and local improvements that remain globally inferior, do not
change the clock. Newly available or competitive search branches therefore
receive a short opportunity to progress without extending a wave by one
complete patience period per candidate.

When the shared patience expires, all unresolved workers are interrupted and
queued candidates are not started. Candidates that already produced a witness
remain `SAT`; interrupted or unstarted candidates without a witness become
`UNKNOWN`. scBOLT then selects the best successful candidate deterministically
by objective value and candidate index. The patience clock is newly initialized
for every wave.

After a witness is selected:

1. the best successful candidate domain becomes the current domain;
2. scBOLT constructs a wave of larger candidate domains of the same size;
3. every candidate contains the complete current domain but differs in the
   additional nodes selected by its deterministic ordering;
4. the current witness is injected into every candidate as a soft heuristic;
5. the candidates are evaluated in parallel, using one Clingo thread each and the
   same leader-based wave patience as during acquisition;
6. scBOLT selects the best successful candidate deterministically by stage
   objective and then by candidate index;
7. the selected candidate and its best witness become the current domain and
   witness;
8. scBOLT evaluates the retained-node yield of the expansion and may refresh
   its unproductive additions at constant domain size;
9. expansion resumes after the configured yield is reached, the configured
   number of refreshes has been attempted, or all distinct refresh domains
   have been exhausted;
10. when the next expansion would be the complete domain, scBOLT starts a
    complete-domain solver portfolio from the retained witness;
11. a worker certifying the complete-domain optimum interrupts the remaining
    portfolio and makes further refinement unnecessary;
12. otherwise, after shared wave patience, the best deterministic witness is
    retained; when the selected strategy differs from `bb,lin`, a second
    `jobs`-wide portfolio resumes from it using `opt` and `bb,lin` with distinct
    deterministic solver profiles;
13. a certified refinement worker interrupts its siblings. At an intermediate
    clause bound, clause-bound patience limits this portfolio; at the target
    bound, only certification or the global stage timeout stops it.

A grounding-capacity failure is local to the candidate that encountered it and
is therefore classified as `UNKNOWN`; the other portfolio candidates continue.
Domain continuation can recover a useful witness from tractable subdomains, but
it cannot certify a complete domain whose grounded ASP program exceeds Clasp's
internal representation limit. When this happens, scBOLT retains an available
witness as a partial, non-certified solution; without a witness, the stage
fails. Certifying the complete domain requires reducing it, for example by
using a more restrictive prior network.

When `SEED` computed its witness, the initial `LOCK` domain is the union of its
selected nodes and the nodes required by the lock problem. Every expansion
candidate contains this complete core. The candidate universe is exactly the
complete `SEED` input domain; witnessed nodes are mandatory solver constraints,
while newly tested nodes remain optional. A forwarded or absent witness
bypasses lock solving rather than starting a new acquisition portfolio.

The same policy is applied at every clause bound. After completing a bound
`q`, scBOLT uses the retained solution as the base domain for `q+1`:

```text
next base domain = retained solution nodes + required nodes
next witness = retained structural witness
```

The retained nodes are present in every candidate subdomain; they do not
become mandatory solver constraints. Because `max-clauses` is an upper bound, a
witness found at `q` remains admissible at `q+1` and provides a valid heuristic
for the new expansion. For a retained solution of 500 nodes in a complete
550-node domain, midpoint expansion therefore visits domains of sizes 525,
and 538 before the final complete-domain wave. The terminal-step
threshold is one percent of the complete domain, bounded between 3 and 10
nodes. When the next midpoint increment does not exceed that threshold, scBOLT
folds all remaining nodes into that terminal wave instead of scheduling
several tiny terminal waves.
This rebasing also applies when a clause bound ends through patience or without
a new complete-domain witness.

For example, a witness retaining 230 nodes in a 250-node domain can warm-start
several alternative 380-node domains. Every 380-node candidate contains the
same initial 250 nodes, while their 130 additional nodes differ. The selected
380-node domain and its best witness normally form the common base of the next
expansion wave. If its yield is insufficient, a constant-size refresh instead
preserves the initial 250-node domain and all newly selected witness nodes while
replacing only the remaining additions. Expansion domains are therefore nested
along the productive path, whereas refresh domains deliberately replace the
unproductive part of one expansion shell. Within one wave, sibling candidates
are not nested relative to each other. This gradual and diversified expansion
avoids both reintroducing the original complete-domain bottleneck immediately
and committing permanently to the node order that produced the first witness.

Expansion sizes also use midpoints. After retaining a domain `D`, the next
target lies halfway between `D` and `G`. If a complete expansion wave produces
no successful candidate and no definitive `UNSAT` result, scBOLT first spends
the constant-size refresh budget on new candidate compositions. If none
succeeds, it halves the expansion step while preserving `D` and its witness. At
an irreducible one-node step, one `opt` and `bb,lin` portfolio is attempted; a
second unresolved result marks continuation exhausted at that clause bound. A
midpoint step at or below the adaptive terminal threshold is coalesced with all
remaining nodes, avoiding successive tiny terminal expansions. The upper bound
of 10 keeps this shortcut conservative on large initial domains.

For a successful expansion from `D0` to `D1`, scBOLT measures:

```text
expansion capacity = |D1| - |D0|
cumulative gain = |best solution on D1| - |solution on D0|
domain yield = cumulative gain / expansion capacity
```

The baseline domain and solution remain fixed while `D1` is refreshed, so the
gain is cumulative across refresh waves and the denominator is never increased
by resampling. An improvement of the primary important-node objective is always
considered productive. Otherwise, expansion continues when the cumulative gain
reaches `minimum-domain-yield`.

When the yield is insufficient, scBOLT protects `D0` together with every node
used by the best current witness outside `D0`. It then fills the remaining
places up to `|D1|` with previously untested deterministic samples. A net gain
of one retained node does not necessarily imply one protected addition because
a new witness may add several nodes while dropping older selected nodes. The
protected set is therefore derived from the actual witness rather than from the
numeric gain alone.

At most `maximum-domain-refreshes` constant-size refresh waves are attempted for
one acquisition or expansion size. A fully unresolved wave consumes this same
budget before the target size is reduced. After a successful expansion, its
remaining budget may instead refresh an insufficient-yield shell. The limit is
reset only after the domain size changes; objective improvements do not reset
it. Reaching the limit or exhausting every distinct candidate composition
advances the continuation policy with the best retained witness. Setting
`maximum-domain-refreshes: 0` disables all constant-size refreshes, while
`minimum-domain-yield: 0` disables only yield-based refreshes.

Acquisition, expansion, constant-size refresh, and the initial complete-domain
wave use the Clingo mode and strategy selected by the user. This lets an anytime
strategy such as `bb,inc` grow witnesses quickly without paying the cost of
linear refinement on every intermediate domain. If no global objective
improvement occurs before the clause-bound patience while the domain is still
incomplete, one strategy fallback may resume expansion at the same clause bound
with `opt` and `bb,lin`. The fallback starts from the retained domain and witness
and receives a fresh clause-bound patience. If it also stalls, scBOLT advances
to the next clause bound. No fallback is performed when the current strategy is
already `bb,lin` or the mode is `ignore`.

After the complete domain is reached, and only when its portfolio has not
certified the optimum and used a strategy other than `bb,lin`, one additional
complete-domain portfolio resumes from the best witness with `opt` and
`bb,lin`. This terminal refinement portfolio occurs at most once per clause
bound. It is skipped after certification, when `bb,lin` is already active, and
when the user explicitly selects `ignore`.

Domain yield and solver optimality are independent. A candidate may have a
certified optimum with low yield, while an uncertified intermediate witness may
already exceed the yield threshold. `minimum-domain-yield` controls domain
scheduling; Clingo completion and optimization mode control certification.

The two parallelism controls are not nested:

```yaml
jobs: 8
clingo-threads: 1
```

`jobs` is the maximum number of independent workers evaluated simultaneously in
every acquisition, expansion, refresh, or complete-domain exploration wave,
with one Clingo thread per worker. The optional terminal refinement is also a
`jobs`-wide portfolio with one thread per worker. Clause continuation changes
its clause bound sequentially; it does not run several clause bounds at once.
When domain continuation is disabled, the ordinary stage-level solver instead
uses `clingo-threads`. These controls are never multiplied.

When no worker-cost estimate is available, a wave starts with one probe
candidate. Once that candidate has completed ASP grounding, the coordinator
observes the resident memory of the complete selection process for two seconds.
The observed process-wide RSS increase and concurrency high-water mark provide
a conservative per-worker estimate. Later waves reuse the largest retained
estimate, scaled with candidate-domain size and the active clause bound, rather
than repeating the probe.

After the probe, or immediately when a previous estimate is available,
remaining candidates are considered at two-second intervals up to `jobs`.
Several candidates may therefore ground concurrently. Before submitting
another candidate, the coordinator reserves memory for every worker still
grounding and for the proposed worker:

```text
current RSS
+ 1.10 * estimated candidate cost * (grounding workers + 1)
<= memory
```

The 10% candidate-cost margin accounts for continued Clingo growth after a
measurement. There is no separately precomputed static portfolio width or 90%
memory ceiling: admission is reevaluated before every launch. If no positive
incremental cost can be measured, the live memory guard remains authoritative.
As the wave runs, the retained per-worker estimate can increase but never
decrease.

If resident memory nevertheless exceeds `memory`, the least advanced active
candidate is interrupted before another candidate is considered, while at
least one solver instance is always retained. After every wave, scBOLT collects
unreachable Python objects and, on Linux, asks glibc to return unused native
arenas to the operating system. A candidate that already emitted a witness
remains eligible for selection; otherwise a memory-interrupted candidate is
reported as `UNKNOWN`.

This policy adapts effective portfolio width as domains and Clingo groundings
grow. It is a scheduling guard rather than an operating-system hard limit: one
solver instance may allocate memory faster than the coordinator can react, and
the single retained instance is allowed to continue even when it alone exceeds
the configured budget.

Each candidate owns an independent BoNesis problem and Clingo control. The
patience clock and leader objective belong to the coordinating wave, not to an
individual candidate. Portable Python worker threads coordinate these controls
on Linux and macOS; the Clingo solves themselves execute outside the Python
GIL. Only the coordinator writes outputs and renders progress. An interactive
terminal displays one reusable progress line per portfolio candidate, including
its queued, grounding, solving, or terminal state, whereas log files retain
only completed wave summaries and solver outcomes. The `certified` summary
field counts candidates that proved optimality for their own evaluated domain,
while `sat` counts successful candidates without such a certificate. These
categories are exclusive. A certificate on an incomplete subdomain never stops
the other domains.

Worker profiles and their candidate-index tie-breaking are deterministic for a
fixed `seed`, clause bound, wave and `jobs` value. Wall-clock patience and timeout
boundaries can nevertheless observe different subsets of those deterministic
paths on machines with different scheduling or performance. Reproducible
search construction therefore does not imply bitwise-identical partial output
from a time-limited parallel run.

Expansion progress starts from the objective of the inherited witness for
every candidate. Although each Clingo control must reconstruct a model on its
larger domain, scBOLT does not display a regression below the solution already
retained by the continuation algorithm. Candidate progress therefore reports
the best inherited or locally improved objective, rather than restarting
visually from zero.

Sequential clause-bound progress follows the same rule: before Clingo emits a
new model, its `0it` display reports the objective inherited from the preceding
bound. All solver progress bars are transient and cleared when their solve
finishes or is interrupted. This applies to classic optimization, clause and
domain continuation, target optimization, and Boolean network enumeration.
Durable `INFO`, `WARNING`, and `RESULT` messages retain the solver history.

### Special Cases

The combined domain and clause transition policy is:

- **Complete domain `UNSAT`:** the current clause bound is genuinely
  insufficient. Advance immediately from `q` to `q+1`, then restart domain
  continuation at the new clause bound.
- **Complete domain `UNKNOWN` without a witness:** the complete-domain search
  is a computational bottleneck. Continue searching smaller or compositionally
  different domains at the same clause bound.
- **Unresolved complete-domain portfolio with a retained witness:** preserve
  the incumbent solution and its witness rather than failing. At an
  intermediate clause bound, advance to the next bound. At `max-clauses`, fall
  back to ordinary complete-domain target optimization from that incumbent. A
  Clasp capacity failure remains an explicit capacity outcome handled by the
  existing partial- or fallback-solution policy.
- **Expansion wave without a successful candidate:** retain the last successful
  witness and domain. When every candidate is unresolved, first refresh the
  candidate compositions at the same size, up to
  `maximum-domain-refreshes`; then reduce the expansion step. Individual
  `UNKNOWN` candidates do not block successful siblings.
- **Successful expansion with insufficient yield:** retain the best witness,
  protect its useful additions, and refresh only the remaining expansion shell
  at constant size. Continue expansion after the yield threshold,
  `maximum-domain-refreshes` refreshes, or candidate-space exhaustion.
- **Certified candidate optimum without sufficient yield:** treat the candidate
  as `SAT` and fully solved for its exact subdomain, but continue refreshing
  other compositions at the same size. Certification does not imply that a
  different subdomain cannot improve the retained objective.
- **Minimum unresolved boundary:** after the constant-size refresh budget is
  exhausted and the domain step can no longer be reduced, try one portfolio
  with `opt` and `bb,lin` when it differs from the current strategy. If that
  portfolio remains unresolved, advance to the next clause bound. At
  `max-clauses`, resume ordinary complete-domain target optimization from the
  retained witness instead of repeating the same domain wave.
- **Witness found:** make the first witness the wave leader, allow newly
  competitive candidates to join its objective frontier, then use the selected
  leader for expansion when shared wave patience expires.
- **Complete domain `UNSAT` at `max-clauses`:** no solution exists for the
  complete problem represented by the current constraint set and regulatory
  domain.

If no witness is found at `q=1`, domain continuation can therefore be restarted
at `q=2`. If a witness is found, domain continuation can continue at the same
clause bound by expanding its domain progressively. It is therefore neither
restricted permanently to the first clause bound nor limited to first-witness
acquisition.

Domain continuation supports the `SOFT`, `RELAXED`, `SEED`, and `LOCK`
node-selection stages. It does not apply to `max-consts`. `SOFT`,
`RELAXED`, and `SEED` use adaptive acquisition when they must solve without a
witness. `LOCK` is expansion-only for a witness computed by `SEED`; it forwards
the `SEED` output in all other cases.

It is enabled by default for `RELAXED`, `SEED`, and `LOCK`, and disabled by
default for `SOFT`.

Domain and clause continuation are independent. With clause continuation
disabled, domain continuation operates directly at `max-clauses`. With domain
continuation disabled, each enabled clause bound is solved on the complete
domain. When both are enabled, witness acquisition and expansion operate within
each clause bound as needed.

## Combined Control Flow

For one node-selection stage without an initial witness, the intended control
flow is:

```text
for q in 1..max_clauses:
    while no witness exists:
        evaluate candidate domains in parallel

        first candidate enters solving:
            start shared wave patience

        each later candidate enters solving:
            ensure configured wave patience / 2.5 remains

        first SAT:
            set the wave leader
            reset shared wave patience

        strictly better (important nodes, total nodes):
            replace the wave leader
            reset the objective frontier to the new leader
            reset shared wave patience

        different candidate first reaches the leader objective:
            add it to the objective frontier
            ensure configured wave patience / 2.5 remains

        repeated equal or globally inferior objective:
            do not reset shared wave patience

        shared wave patience expires:
            interrupt unresolved workers
            retain the best successful domain and witness

        UNSAT across the candidate wave:
            increase the target size and generate another wave

        UNKNOWN in the candidate wave:
            refresh candidate compositions at the same size
            after the refresh budget, reduce the target size
            at the minimum size, try opt + bb,lin once
            if still UNKNOWN at an intermediate q, continue with q+1
            if still UNKNOWN at max_clauses, use target optimization

        UNSAT on the complete domain:
            continue with q+1

    while the next expansion remains a proper subdomain of the complete domain:
        construct a wave of equally sized candidate supersets
        inject the current witness into every candidate
        evaluate candidates in parallel with one Clingo thread each

        first SAT or strict portfolio improvement:
            update the wave leader
            reset shared wave patience

        new frontier candidate with an equal objective:
            ensure configured wave patience / 2.5 remains

        one or more successful candidates:
            after wave completion, select the best candidate deterministically
            retain its domain and best witness

            compute cumulative retained-node gain / expansion capacity

            insufficient yield:
                preserve the previous domain and useful witness additions
                resample the remaining slots at constant size
                stop after maximum_domain_refreshes refreshes
                or candidate-space exhaustion

            sufficient yield or refresh limit:
                continue to the next midpoint expansion

        no successful candidate:
            preserve the previous witness
            refresh added nodes at constant size
            after the refresh budget, reduce the expansion step
            at a one-node step, try opt + bb,lin once
            if still unresolved at an intermediate q, continue with q+1
            if still unresolved at max_clauses, use target optimization

        clause-bound patience reached before the complete domain:
            if the mode is not ignore and the strategy is not bb,lin:
                retain the best domain and witness
                switch once to opt + bb,lin at the same q
                reset clause-bound patience and resume expansion
            otherwise:
                continue with q+1

    if domain continuation is enabled:
        evaluate deterministic complete-domain solver profiles in parallel
        stop immediately if one worker certifies the global optimum

        otherwise, after domain-wave patience:
            retain the best witness
            if mode is not ignore and strategy differs from bb,lin:
                start one complete-domain jobs-wide portfolio with opt + bb,lin
                at an intermediate q, stop at clause-bound patience
                at max_clauses, stop only at certification or the stage timeout
            otherwise:
                do not repeat the same refinement strategy

        if completion or refinement remains unresolved:
            preserve the incumbent solution and witness
            surface Clasp capacity to the partial/fallback policy
            at an intermediate q, continue with q+1
            at max_clauses, run ordinary complete-domain target optimization

    otherwise:
        optimize the complete domain at q with one stage-level instance,
        using the selected strategy and clingo_threads

    if the theoretical maximum objective is reached:
        stop

    if q < max_clauses:
        rebase the next domain on the retained solution and required nodes
        preserve the retained structural witness
        continue with q+1
```

Staged constraint enforcement surrounds this control flow: each selection
module uses its own active constraint set and passes a reduced domain or
structural witness to the next module.

`LOCK` enters the same control flow after the acquisition loop only when
`SEED` computed a witness:

```text
SEED witness + mandatory witnessed nodes -> initial lock domain
                                           -> expansion portfolios
                                           -> complete SEED input domain
                                           -> optional refinement portfolio
```

Consequently, disabling `domain-continuation-lock` restores direct
complete-domain lock optimization, while `timeout-lock: 0` still bypasses lock
solving entirely and retains the seed solution.

## Subset-Minimal Warm Start

`LOCK` stores both its retained node set and the corresponding structural
witness when one exists. Before subset-minimal network enumeration, scBOLT
converts this witness to the canonical clause representation required by the
inference encoding. Redundant conjunctive terms are removed and the remaining
terms are renumbered deterministically. With an explicitly empty witness file,
enumeration starts normally without a warm start.

The canonical witness is injected as a Clingo heuristic, not as a constraint.
It therefore guides acquisition of the first subset-minimal network without
changing the admissible solution set. Subsequent enumeration remains governed
by projected domain-record enumeration. With parallel inference, the warm
start is combined with the BoNesis subset-minimal solver portfolio.

## Resumable Subset-Minimal Enumeration

Each `bn-submin` network is written to a temporary directory and published
atomically only after all of its requested files are complete. scBOLT samples
the enumeration process RSS every second while refreshing the progress
bar. The projection adds twice the most recent non-negative one-second RSS
growth to the current RSS. As long as the projected RSS remains below `memory`,
the current Clingo portfolio runs uninterrupted. A plain integer `jobs` value
starts at no more than 14 parallel Clingo workers; an explicit Clingo parallel
mode retains its requested width.

When projected RSS reaches the configured budget, scBOLT interrupts the
portfolio, retains every complete network, releases its solver state, and
starts a fresh portfolio. Previously generated influence graphs and all their
supergraphs are excluded, so enumeration continues with the remaining global
subset minima. The progress count, elapsed time, and average rate remain
cumulative across these restarts. If a memory-limited cycle produces no
complete network, the next portfolio uses half as many workers. Repeated failure
with one worker reports that enumeration cannot progress within the configured
memory budget. A cycle that checkpoints at least one network retains its
current portfolio width.

After an external interruption, the next interactive invocation offers:

```text
1) restart
2) resume
3) exit
```

Resume is the default. Non-interactive invocations resume automatically. An
incomplete network directory is discarded; complete numbered outputs remain
available as checkpoints. The checkpoint fingerprint covers the inference
inputs and settings; incompatible checkpoints restart automatically rather
than mixing solution spaces. `--reset-target=bn-submin` still requests a fresh
enumeration.

## Configuration Reference

`<stage>` denotes `soft`, `relaxed`, `seed`, or `lock`, except where a smaller
set is stated explicitly. The explicit parameter names below form the current
solver interface.

### Problem Definition

| Parameter | Meaning |
| --- | --- |
| `prior-knowledge` | Regulatory resource or custom influence graph defining the complete structural domain. |
| `prior-gene-scope` | Optional transcriptomic restriction applied to that structural domain before selection. |
| `max-clauses` | Maximum number of conjunctive terms joined by OR in each Boolean update function. |
| `seed` | Master seed used to construct deterministic domain portfolios, derive complete-domain worker seeds, and resolve reproducible ordering choices. |

Resource-version parameters such as `geneinfo-version`, `omnipath-version`,
`hcop-version`, `dorothea-api`, `dorothea-compatibility`, and
`dorothea-levels` also affect the complete domain when a built-in prior is
used. They define the problem itself rather than the solver strategy.

### Staged Constraint Enforcement

| Parameter | Meaning |
| --- | --- |
| `bounded-nonreach` | Optional shared non-reachability certificate bound. When omitted, BoNesis uses the number of nodes in the regulatory domain. |
| `strong-constants-scope` | Constraint scope and placement of the single `max-consts` pass: `soft`, `relaxed`, or `full`; `none` disables it. |
| `minimize-self-loops-constants` | Whether `max-consts` additionally minimizes one-node feedbacks while optimizing strong constants. |
| `timeout-soft` | Total solver-runtime limit for the soft node-selection stage. |
| `timeout-consts` | Total solver-runtime limit for strong-constant optimization. |
| `timeout-relaxed` | Total solver-runtime limit after intermediate constraints are introduced. |
| `timeout-seed` | Required bounded runtime for complete-constraint seed optimization. |
| `timeout-lock` | Total runtime for lock optimization; `0` skips solving and retains the seed solution directly. |

Each `timeout-<stage>` value covers all solver attempts inside its stage. Its clock
starts when optimization begins and is not reset when the clause bound, domain,
branch, or Clingo instance changes.

### Clause Continuation

| Parameter | Meaning |
| --- | --- |
| `clause-continuation-<stage>` | Enable progressive clause bounds for the selected node-selection stage. |
| `clause-bound-patience` | Shared maximum time without an objective improvement at an intermediate clause bound. Disabled at `max-clauses`. |

Clause continuation supports `SOFT`, `RELAXED`, `SEED`, and `LOCK`. An empty or
zero patience disables early advancement based on missing improvements. Each
stage remains independently enabled through its `clause-continuation-<stage>`
parameter, while the patience is uniform across enabled stages.

### Domain Continuation

| Parameter | Meaning |
| --- | --- |
| `domain-continuation-<stage>` | Enable adaptive first-witness search and progressive witness-guided expansion; `LOCK` expands only a witness computed by `SEED`. |
| `domain-wave-patience` | Full solving stagnation time within a `SOFT`, `RELAXED`, or `SEED` acquisition, expansion, refresh, or complete-domain wave. It defaults to five minutes. |
| `domain-wave-patience-lock` | Equivalent wave patience for `LOCK`. It defaults to ten minutes because the last retained nodes are generally harder to consolidate. |
| `minimum-domain-yield` | Minimum cumulative retained-node gain per node added during one domain expansion. Values must be at least 0 and below 1; zero disables yield-triggered refreshes. |
| `maximum-domain-refreshes` | Maximum number of constant-size domain refreshes before expansion resumes. Zero disables refreshes. |
| `memory` | Soft resident-memory budget used to queue and reduce the candidate portfolio while retaining at least one solver instance. |

Domain continuation supports `SOFT`, `RELAXED`, `SEED`, and `LOCK`. The global
`jobs` parameter controls the maximum number of domain-continuation workers
evaluated simultaneously, and every worker uses one Clingo thread. Distinct
candidate domains are preferred; deterministic solver profiles fill only the
slots for which no additional domain composition exists. For `LOCK`, candidate
domains are supersets of the retained `SEED` core and no acquisition portfolio
is run. A forwarded or absent witness makes `LOCK` forward the `SEED` output
instead. Each stage remains independently enabled through its
`domain-continuation-<stage>` parameter. `SOFT`, `RELAXED`, and `SEED` share
`domain-wave-patience`, while `LOCK` uses the longer
`domain-wave-patience-lock`. Both clocks start when the first candidate
completes grounding; each later candidate entering solving or first reaching
the same objective frontier guarantees that at least 40% of the configured
patience remains.
`maximum-domain-refreshes` is shared by all enabled stages and defaults to one
refresh after the initial wave at each acquisition or expansion size.

### Clingo Optimization

| Parameter | Meaning |
| --- | --- |
| `clingo-config-<stage>` | Named Clingo solver preset or custom configuration file used by the stage; defaults to `auto`. |
| `clingo-mode-<stage>` | Optimization handling mode: `opt` for anytime optimization, `optN` for optimum enumeration and certification, or `ignore` to disable optimization objectives and accept a satisfiable model. |
| `clingo-strategy-<stage>` | Clingo optimization algorithm, such as branch-and-bound (`bb,*`) or unsatisfiable-core optimization (`usc,*`). |
| `clingo-threads` | Number of threads used by the stage-level Clingo solver when domain continuation is disabled. |

`clingo-threads` applies to every gene-selection stage, including `max-consts`.
Domain-continuation workers always use one Clingo thread and do not multiply
`clingo-threads` by `jobs`.

When domain continuation is enabled and no strategy is explicitly selected,
`SOFT`, `RELAXED`, and `SEED` start their domain waves with `bb,inc`. `LOCK`
always defaults to `opt` and `bb,lin`, because it consolidates an existing
structural witness rather than acquiring one. If progress stalls, the existing
strategy fallback resumes from the retained witness with `opt` and `bb,lin`.
Without domain continuation, clause continuation keeps its `bb,lin` default.

### Final Boolean Network Inference

`bn-min` enumerates globally minimum-interaction networks without optimizing
the number of constants. When `minimize-self-loops-inference` is enabled, its
lexicographic objective first minimizes the total number of interactions and
then minimizes one-node feedbacks as a tie-breaker. `inference-limit` bounds the
number of tied optima generated; an empty value or zero enumerates all of them.

| Parameter | Meaning |
| --- | --- |
| `minimize-self-loops-inference` | Whether `bn-min` additionally minimizes one-node feedbacks. |
| `inference-limit` | Maximum number of networks generated by `bn-min`, `bn-submin`, or `bn-diverse`; an empty value or zero enumerates all available solutions. |
| `configuration-formats` | Configuration export formats used by final Boolean-network inference. |
| `graph-formats` | Graphviz layouts exported for inferred Boolean networks. |

### Illustrative Seed Configuration

The following configuration shows the default seed strategy.

```yaml
domain-continuation-seed: true
clause-continuation-seed: true
minimum-domain-yield: 0.10
maximum-domain-refreshes: 1

domain-wave-patience: 5m
clause-bound-patience: 30m
timeout-seed: 24h

jobs: 8
clingo-threads: 1

clingo-config-seed: auto
clingo-mode-seed: opt
clingo-strategy-seed: bb,inc
```

At a clause bound without a witness, this configuration evaluates up to eight
candidate domains in parallel with one Clingo thread each. The first witness
becomes the wave leader. Each strict improvement restarts the shared
five-minute patience. The first time another candidate reaches the current
leader objective, the remaining delay becomes the greater of its current value
and two minutes (`5m / 2.5`). Once that patience expires, unresolved candidates
become `UNKNOWN` and the best successful candidate becomes the common base of
the following expansion wave. Expansion waves apply the same rule to larger
candidate domains. An expansion retaining less than 10%
of its added capacity triggers up to one constant-size refresh wave before
domain growth resumes. At the terminal boundary, up to eight deterministic
solver profiles explore the same complete domain for an initial terminal wave;
if none certifies the optimum, its best witness warm-starts a second portfolio
of up to eight `opt` + `bb,lin` workers with distinct deterministic search
profiles. A certified result from either portfolio interrupts its siblings.
Thirty minutes without an objective improvement advances an intermediate clause
bound, while the 24-hour timeout is shared by the complete seed stage.

### Illustrative Lock Configuration

The default lock strategy reuses a witness computed by `SEED` and expands it
without a new acquisition phase:

```yaml
domain-continuation-lock: true
clause-continuation-lock: true
minimum-domain-yield: 0.10
maximum-domain-refreshes: 1

domain-wave-patience-lock: 10m
clause-bound-patience: 30m
timeout-lock: 72h

jobs: 8
clingo-threads: 1
```

Each candidate contains every witnessed node, because these nodes are mandatory
during `LOCK`. The remaining slots sample nodes from the larger `SEED` input
domain. If `SEED` only forwarded its immediate predecessor, if its solution is
already global, or if it has no structural witness, scBOLT skips this solve. If
`timeout-lock: 0`, it retains the `SEED` solution without launching a solver.
Because `LOCK` already defaults to `bb,lin`, it does not repeat an uncertified
complete-domain wave as a separate terminal refinement.

## Time Budgets and Partial Results

Three time controls have distinct meanings:

1. `domain-wave-patience` (or `domain-wave-patience-lock` for `LOCK`)
   bounds stagnation of the best portfolio objective within one acquisition,
   expansion, refresh, or complete-domain wave. Its clock is
   fully reset by the first wave witness and every strict leader improvement.
   The first time a different candidate reaches the current leader objective,
   scBOLT guarantees that at least 40% of the configured patience remains,
   without shortening a longer delay. Repeated equal results from an existing
   frontier candidate and globally inferior results do not change it.
   Expiration interrupts all unresolved workers; workers without a witness
   become `UNKNOWN`, while successful candidates remain eligible for
   deterministic selection. Every constant-size refresh receives a new wave
   patience clock, while the configured refresh limit remains attached to the
   current expansion size.
2. `clause-bound-patience` bounds the time without objective
   improvement across all attempts at one intermediate clause bound. Every
   improvement resets this clause-level patience.
3. `timeout-<stage>` bounds the complete solver execution of the stage and is
   never reset.

Whenever a witness exists, scBOLT writes the best retained node set and its
structural witness as intermediate outputs. A timeout or user interruption may
therefore preserve a partial solution. Metadata must record whether the result
is partial or globally optimal, its node coverage, the effective elapsed time,
and the solver parameters that produced it.

When no witness has ever been found, neither patience expiration nor timeout
may fabricate a partial solution. The correct result remains `UNKNOWN`.
