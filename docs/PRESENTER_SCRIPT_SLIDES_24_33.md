# Presenter script, slides 24 to 33

> My section of the proposal presentation: the end of the literature review, then all of the
> methodology. Target **7 minutes 43 seconds**, inside a 7 to 8 minute slot.
>
> Written to be read aloud at a steady pace, about 115 words per minute. Short sentences on purpose.
> Nothing here needs to be memorised. If you say the same thing in your own words, that is fine.

---

## Timing at a glance

| Slide | Title | Length | Clock |
|---|---|---|---|
| 24 | Predicting a risk is not enough | 45s | 0:00 |
| 25 | Identifying a defect is not enough (Ctd.) | 40s | 0:45 |
| 26 | Explanation quality has to be measured | 45s | 1:25 |
| 27 | Summary | 27s | 2:10 |
| 28 | Methodology (divider) | 5s | 2:37 |
| 29 | An Overview | 45s | 2:42 |
| 30 | Graph construction | 63s | 3:27 |
| 31 | Active learning and Model Training | 70s | 4:30 |
| 32 | Explainability | 93s | 5:40 |
| 33 | GitHub Plugin | 30s | 7:13 |
| | **End** | | **7:43** |

Every slide sits between 111 and 119 words per minute, which is a comfortable speaking pace rather
than a rushed one. The clock leaves about fifteen seconds of slack in an eight minute slot.

**The two slides that carry the argument are 31 and 32.** If you are running late, take the time from
24, 26 and 27, never from those two. There is a cut list at the end.

---

## Slide 24 — Predicting a risk is not enough

**0:00 to 0:45** · *on screen: three bullets and the basketball and sailing figure*

> So far we talked about predicting risk. Now, what comes after.
>
> A risk label alone does not help a developer. They still have to find the problem themselves. In a
> large pull request, that search is the expensive part.
>
> IVDetect and LineFlowDP use GNNExplainer. It puts a weight on every edge and every node feature.
> Then it keeps the prediction the same while switching off as much as possible. Whatever stays on is
> the explanation.
>
> Two properties matter. It works on any model, but it is not deterministic.

*Pause after "not deterministic". That word sets up slide 26.*

---

## Slide 25 — Identifying a defect is not enough (Ctd.)

**0:45 to 1:25** · *on screen: PGExplainer and CFExplainer bullets*

> PGExplainer answers the same question in a different way. Instead of learning one mask, it trains a
> small network that predicts masks. So each new graph costs one forward pass, and the answer is the
> same every time.
>
> The cost is flexibility. The explainer has to be trained on our data first.
>
> CFExplainer asks a different question. It finds the smallest change that would flip the prediction.
> That is closer to a repair hint than to an explanation.

*The contrast is the point: GNNExplainer is flexible but unstable, PGExplainer is stable but has to be
trained. Say "one forward pass" slowly, it is the whole reason PGExplainer exists.*

---

## Slide 26 — Explanation quality has to be measured

**1:25 to 2:10** · *on screen: three bullets and the interpreters figure*

> This is the slide we want to be honest about.
>
> These explainers were tested properly on code models, and the results were not good. Run the
> explainer twice on the same input, and you can get two different answers. A developer cannot act on
> something that changes when nothing changed.
>
> So we measure explanation quality. We do not assume it.
>
> And the gap is on the last line. Nobody has explained risk for a whole pull request, or for several
> risk types at once.

*This slide reports bad news about the method we chose. Deliver it as the reason we evaluate, not as
doubt. The last sentence is where our contribution sits, so slow down and land it.*

**Add only if you are ahead of time** (about 12 seconds):

> There is a second finding. An explanation can be faithful to the model and still point at the wrong
> lines. So we measure two separate things: is it true to the model, and does it land in the right
> place.

---

## Slide 27 — Summary

**2:10 to 2:37** · *on screen: the six-row table. Do not read the table.*

> To summarise the review. Acceptance is not safety. Technical and contextual features together
> predict risk better than either alone. Graphs keep the relationships between them. Active learning
> cuts the labelling cost. And graph explainers ground an explanation in the model's own reasoning.
>
> No approach today does all of this at once.

*Point at the rows as you name them. The last line is the research gap, so pause before it.*

---

## Slide 28 — Methodology

**2:37 to 2:42** · *divider slide*

> That is the review. Now the methodology.

---

## Slide 29 — An Overview

**2:42 to 3:27** · *on screen: the eight numbered boxes. Trace the numbers with your hand.*

> Eight steps. I will follow the numbers.
>
> We collect GitHub data and extract features. Step two builds one graph for each pull request, and we
> store them.
>
> Step four is annotation with active learning. It sends new labels to training, and training sends
> back uncertainty. So four and five are a loop, not a line.
>
> That gives the multi-label risk model. The explainer runs on top of it, and the output is risk types
> with explanations.
>
> The green box is what ships as a GitHub plugin.

*"A loop, not a line" is the one thing to get across here. Everything after this slide is a zoom into
one of these boxes, so keep it fast.*

---

## Slide 30 — Graph construction

**3:27 to 4:30** · *on screen: the graph with the yellow AST subtree*

> The graph we inherit has four node types: pull request, commit, file and author. That is context. It
> says who changed what, and where. It cannot say what the code does.
>
> So we add two node types. A method node for every changed method. Under it, the pruned syntax tree
> of the change, as real nodes.
>
> A count can say complexity went from four to nine. Only the tree can say which statement was added,
> and on which line. That is what makes a line level explanation possible.
>
> One consequence, on the left. We cannot know in advance how deep the tree goes. So we pool each node
> type separately at the end, and then an AST node reaches the classifier however deep it sits.

*The "count versus tree" sentence is the justification for the whole slide. If a supervisor
remembers one line from slide 30, it should be that one.*

*Point at the yellow nodes when you say "as real nodes". They are the visual difference from what the
seniors built.*

---

## Slide 31 — Active learning and Model Training

**4:30 to 5:40** · *on screen: the loop diagram. Trace the SZZ arrow on the left first.*

> Two heads on one shared encoder. Follow the SZZ labels on the left.
>
> If SZZ finds no defect, the pull request is non-risky. That is free. We never pay to label it. If a
> defect was traced, it goes to the candidate pool.
>
> Only the pool is paid for. The model tells us which ones it is least sure about. An LLM oracle
> labels those, and disagreements escalate to a human. Agreed labels go back into training.
>
> Now the head at the bottom. It is trained on every SZZ label, from both branches. This one matters,
> and I will come back to it. The four risk types all describe the code. Only this head can say a
> change is risky for a reason that is not in the code.

*Three beats: labels are cheap, only the uncertain ones cost money, and the coarse head is a second
axis and not a leftover.*

*The last three sentences are the ones to deliver slowly. "I will come back to it" sets up slide 32,
so make sure you actually do.*

---

## Slide 32 — Explainability

**5:40 to 7:13** · *the biggest slide. Work left to right, then drop to the red strip at the bottom.*

> This is the explanation component.
>
> On the left, one pull request as a graph. On the right, the model predicted performance and
> maintainability. Security and bug are below threshold, so they get no mask. We do not explain what
> we did not predict.
>
> The coarse head gets a mask too, on every pull request.
>
> GNNExplainer is the green box. It puts a gate on every edge and every node feature. Two penalties
> push those gates down. The rule is simple. Turn off as much as possible, while the prediction stays
> where it was. What is left on is the explanation.
>
> The bottom strip is how that becomes readable. We group the surviving nodes by method, resolve them
> to a file, a method and a line, then fill a fixed template. A language model may rewrite the
> sentence, but it may not add, reorder or invent. Every number is copied, not generated.
>
> Now look at the concern box. No file and no line. The reason is that this is the author's first
> contribution. That is a real risk, and no code label can say it.

*This is the payoff slide. Four things to land, in order:*

1. *Below threshold means no mask. We do not explain a prediction we did not make.*
2. *The gate mechanism, in one sentence: turn off as much as possible, keep the prediction.*
3. *The template does the writing, the language model only rewrites, and it is checked.*
4. *The concern box has no line number, and that is correct rather than missing.*

*If you feel the room getting lost in the green box, skip the penalties and just say "it learns which
parts it can switch off". The mechanism is not what they will ask about.*

---

## Slide 33 — GitHub Plugin

**7:13 to 7:43** · *on screen: webhook, service, and the screenshot of review comments*

> Last slide from me. The developer opens a pull request. A webhook calls our service. The service
> builds the graph, runs the model and the explainer, and posts back through the GitHub API.
>
> The reviewer sees a checks summary with the verdict, and review comments on the lines themselves.
> Nothing new to install, and nothing new to learn.

*Then hand over: "Next is evaluation."* (Change that line to match whoever follows you.)

---

## If you are running late

Cut in this order. Each line is safe to drop on its own.

| Cut | Saves | Where |
|---|---|---|
| 1 | 12s | Slide 26, the optional "second finding" paragraph, if you added it |
| 2 | 10s | Slide 24, the last two sentences about the two properties |
| 3 | 10s | Slide 27, say only "acceptance is not safety, and no approach does all of this at once" |
| 4 | 15s | Slide 32, drop the two penalties. Say "it learns which parts it can switch off" |
| 5 | 10s | Slide 29, drop the sentence about the green box. Slide 33 covers it anyway |

That is just over a minute. **Do not cut** the coarse head paragraph on slide 31, the "count versus
tree" sentence on slide 30, or the concern box on slide 32. Those three are the new contributions in
this section.

## If you are running early

Add the slide 26 optional paragraph, and on slide 31 add:

> Roughly forty thousand pull requests carry an SZZ label. A few hundred carry a risk type. The
> coarse head is the only route by which those forty thousand reach the encoder.

---

## Likely questions, and short answers

**"Why not just add process risk as a fifth label?"**
> Because there would be no ground truth for it. Our four categories come from annotators reading
> follow-up issue reports. No issue report says a change broke because its author was new. A fifth
> output would be trained by nothing.

**"GNNExplainer is not deterministic. You said so yourself. How can you ship it?"**
> We report the variation instead of hiding it. We run it with fixed seeds and measure how much the
> explanation moves. If it moves too much, that is a result we report. PGExplainer is the stable
> alternative and we keep it as a comparison.

**"Is the explanation causal? Are you saying this line causes the bug?"**
> No. We say these are the parts of the change the model relied on. The wording rules in the report
> are written to keep it there, and the language model is forbidden from causal wording.

**"Why two heads instead of one?"**
> They answer different questions. One asks how much concern the change deserves and can fire on the
> author or the history. The other asks what kind of code risk it is. A first-time contributor can
> also have written a maintainability problem, so we need both.

**"Won't the AST blow up the graph?"**
> We prune to the changed subtree, not the whole file. And because we pool per node type, a large
> tree does not swamp the handful of process nodes.

**"Where does the golden set come from?"**
> It is a manually annotated set built by the previous team, and active learning extends it.
> *(See the note below before you say this.)*

---

## Things in the deck worth checking before the talk

Not script issues, but a supervisor could pick at them.

1. **Slide 24 and 25 have different titles**, but 25 is marked "(Ctd.)". Slide 24 says "Predicting a
   risk is not enough" and slide 25 says "Identifying a defect is not enough". Make them the same.

2. **Slide 26 says "two studies" but cites only [32].** The second study, "Beyond Fidelity", is not in
   the reference list at all. Either add it, or change the wording to one study. This is the kind of
   thing that gets noticed.

3. **Slide 32, the concern box says "Authors first contribution".** It should be "Author's first
   contribution".

4. **Slide 36 says a manually annotated golden dataset "is available".** We could not locate that file
   anywhere in the inherited repository or database. If someone asks you where it is, it is safer to
   say it is being recovered from the previous team than to say it is in hand. Worth settling with the
   team before the talk, since the answer belongs to whoever presents slide 36.

5. Slide 30's caption reads "Global per node type readout should be taken because the graph depth from
   PR node cannot be determined." It is correct but hard to read aloud. The script says it in plain
   words instead.
