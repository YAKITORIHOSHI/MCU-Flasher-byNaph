---
name: frontend-design
description: "Maintain the assistant's chip-style agent list and its disclaimer panel, expandable notification and device cards, glass AI review bars, two-column Lite Resources, fitted Lite pickers, aligned ticket filters and count tiles, automatic Lite board targets, readable Auto-Save fields, safe glass-page lifetimes, installed Lite resources, native sample viewing and readable short ticket dashboards. Maintain modal Lite dialogs with compact action rows, responsive Lite controls, visible Stop, native Windows Developer Access and modeless portals alongside MCU Flasher glass workspaces, popovers and menus, round close marks for terminals and notices, short snapshot entrance motion and compact tab reveal, paper Developer Access dropdowns, in-button save spinners and stable badge layouts, responsive editor/terminal surfaces, quiet Assistant loading without counters and dedicated ticket creation forms. Name live Terminal and Assistant sessions in Ghost Sketch, project switch and restart confirmations. Show the native Assistant startup animation and Project Terminal interactions on POSIX. Show Windows Assistant install activity and apply live terminal sizes with quiet automatic reviews."
license: Complete terms in LICENSE.txt
---

# Frontend Design

The assistant list (`main/qt/agent_chooser.py`) is drawn as a chip with one lead per
agent: names without "CLI", `(Built-in)` beside OpenCode and an italic green
`(Downloaded)` beside the other agents found on the computer. A row and its leads light up
only under the pointer. Keyboard focus uses a separate outline. One click starts the agent,
and right-click offers Uninstall. The top
strip (44 px) holds pin 1, the "AI CLI" silkscreen and a 24 px circled i with even room
around it. The i opens the disclaimer, never a hover card: a near-solid sheet of the theme's
surface over a veil that covers the whole list, with a red "Disclaimer" heading (the theme's
readable error ink), the purpose lines in bold and a round close mark that turns red under the
pointer. The project selector's Cloud section uses the same liquid glass as Settings: glass
inputs, rimmed list rows and liquid buttons with an accent primary. Notification and device cards (`main/qt/card_browser.py`) keep one
selectable document with painted glass sheets and an arrow per card. The AI review
bar uses frosted capsules (`--ai-bar`, `--btn-*`) without blur on constrained PCs.

Lite's Connection card goes directly from Board/Recent boards to Serial port, then
Upload speed. The monitor baud is in the Serial monitor's status row. Resources and
Open sketch share one size; sample code sits beside its list when there is room.
Selecting a board configures the main catalog's default platform/framework; do
not expose a second framework/platform dropdown or stale override selection.
Keep the internal exact target for action readiness and preserve short layouts.


PageBackdrop coalesces geometry events through an owned single-shot QTimer.
Validate native widget lifetimes, stop queued updates and remove ancestor filters
when the source view is destroyed. Retained Python wrappers cannot call a deleted
native view. Keep all native display scales in the renderer matrix.

## Installed resources and short ticket dashboards

Lite Resources opens on installed libraries and downloaded board definitions.
Keep indexed virtual rows with left-aligned name/version/origin, filtered sample
file lists and its native read-only paper code viewer. Cache syntax layouts and
Unicode find indexes; Ctrl+F, F3/Shift+F3, case matching and copy remain usable at
small sizes. Allocate real reading height when code opens, and scroll short
screens. Registry search belongs under Find more. Shared package
origins use plain labels, and each package's `Package files:` progress replaces
one monitor row without suppressing compiler diagnostics or reader scrollback.
Developer Access gives Search and the three filters the same styled height.
The filter boxes fill equal cells between Search's edges at laptop widths.
Inset the count tiles from the ribbon's painted border and offset shadow.
Reflow title/actions before squeezing their labels. A short portal scrolls its
whole dashboard with complete metric/control minima and a usable ticket viewport.
Inspect actual half-laptop and short captures; geometry containment alone cannot
prove that compressed text remains visible.

## Lite modal dialogs

Open sketch, Resources and the board picker are modal over a light black
backdrop (stronger in Dark); the workspace behind takes no input and Escape
closes the top dialog. Use `picker_window` to fit the full frame inside the
workspace, including the title bar and shadow. Dialog button rows use
`action_row()` so they are exactly as tall as their controls. Give the board
results and recent sketches their own scroll areas and keep the search, path
and confirmation controls visible. Ports and recent sketches held by other windows stay listed,
disabled, with "(in use)" or "(open in another window)" and a tooltip.

## Lite screen fit and independent Developer Access

Keep Lite's Stop present with worker-authoritative enablement and explanations.
Pack complete custom button scopes before painting; reserve solid, visible
scrollbar gutters outside Sketch/Connection cards and their shadows. Account for
both monitor scrollbars in its frame height. Apply native scaling once, fit on
monitor changes, and use Monitor/Sketch & Connection views at narrow widths.
Short layouts and bounded project/board/Resources dialogs scroll without changing
fonts, selections or logs; narrow dialog action rows stack before clipping.

The Windows portal's console stays suppressed while SW_SHOWNOACTIVATE explicitly
shows its native window. Ready checks native visibility, foreground activation
requires a successful owned grant, and repeat gestures preserve maximization.
The main portal is modeless and independent of the workspace's modal ancestry;
its forms/notices open nonblockingly and block only the portal. Bootstrap's
button alternates Technical details / Activity summary. The Windows MicroPython
activity shows the two builds and a pending count with the same progress rows.
Technical details retains board labels on full build output. Verify real renderer
captures on owned displays and keep simulated scale evidence distinct.
On Windows, keep WinGet spinner and download lines in Technical details.
Show the real setup phase in the footer through the Node.js download, installer
and npm check, then show OpenCode while its install runs. While WCH setup waits
for a user action, keep the instruction visible with an indeterminate bar.


## Lite Windows interactions

Lite remains a separate Rust/egui application in LITE-MODE, with its existing
paper/charcoal/yellow neobrutalism rather than the main workspace's glass.
Use the main board picker's 48-pixel logical rows, left-aligned title/subtitle,
bounded truncation, recent grouping and explicit Select Board confirmation.
Count completed logo pointer releases once per egui frame, including batched
input and layout retries. Reuse the current main portal in an owned private
helper with readiness acknowledgement, exact-PID Windows foreground permission
only while Lite is foreground (resolve venv redirectors to a verified owned GUI
child), and accepted-close shutdown without buffered
stdin daemon locks. Verify actual helper processes with mocked accounts/vault/
network, fractional-scale row geometry and the isolated Lite Windows workflow.
Native Windows Server evidence does not qualify Windows 11 or physical USB.

## Terminal close controls and portal details

Terminal tabs use explicit TabCloseButton painting; native stylesheet close
primitives can disappear. Both Windows and POSIX session bars share
`terminal_tab_rules` (glass tabs, solid selected chip), so the mark's ink always
matches the tab painted under it: chip ink when selected, text ink otherwise, a
red disc with a white cross under the pointer. Keep the 22x18 target inset from
the chip's rounded end and stable label geometry. Floating editor notices, the
declaration list and library preview tabs use the round `.mcu-close` mark, never
a "Close" text button. svg_icons measures the mark's contrast against the tab
actually painted under it in every theme.

Floating editor surfaces (AI bar, its toggle, notices, the declaration list, the
definition card and Monaco's own widgets) are glass: the per-theme `--popover`
tint, backdrop blur, a lit top rim and soft shadow. Never use the opaque
`--bg-dark`/`--hover-bg` blocks for them. Qt menus use GlassMenu. Entrance motion
stays short (140-190 ms), never moves native popup windows and switches off with
Windows' animation setting or MCU_FLASHER_REDUCED_MOTION=1. A dropdown hides its
live rows before the first frame and animates one cached image of its resting
state: fading live rows re-rendered every row each frame and stuttered, and
starting after the first paint made it blink. Compact icon tool strips reveal
only the selected tool's name.

Developer Access dropdowns explicitly select paper popup mode in combo_popup.py:
cream/white paper, black border, yellow selection and native list behavior.
Workspace combos keep glass. Center severity inside its card row. New/Edit show
progress inside the Save button, spinning in place of its icon, with the button
reserving both labels' widths so nothing in the footer moves. Deleting a ticket
removes only its card; never grey out or rebuild the whole list for it.
Keep category removal feedback wrapped, drafts intact and sort/filter controls
reachable in narrow windows.

Assistant startup uses the same Qt card on every desktop. Keep its static phase
trace and slow-start help while the fitted Windows WebView renders behind it.
Reveal the first interactive frame without an intermediate web loader.
New ticket opens only its dedicated dialog, with no inline
form or provisional card in the dashboard. Add a card after creation succeeds;
cancelled and failed drafts leave the list intact. A failed cloud delete
restores its card and gives clear feedback.


## Short native window budgets

Keep active tool controls and a complete chosen-font reading line inside the
workspace before allocating remaining height to the editor. A stacked preview
must receive a shorter resize before computing its new reading minima; do not
let the previous splitter minimum pin native Windows after a font change.
For a very narrow editor review bar, optional source metadata may shrink with
ellipsis while decision text and 28px navigation targets stay fully visible.
Retain full metadata in tooltips and accessible descriptions. Verify actual
native viewport dimensions, complete ancestor bounds and preserved focus/state.

## SVG action contract

Use the local `src/assets/icons/actions/*.svg` family for application-owned marks.
Keep geometry original: chamfered silhouettes, routed strokes and open terminals.
Keep text and SVG state separate; no decorative emoji or icon-font glyphs in
controls, generated app messages or editor chrome. Retain accessible action names
when compact buttons hide text. Render normal/active/disabled inks from the actual
widget palette, including colored action fills; Developer Access retains its
paper inks.
Preserve list selection/scroll callbacks and explicit CLI board choices.
Compatibility warnings use `SOFT_WARNING_PREFIX` and the shared classifier,
including older stored cautions; never infer severity from an empty prefix.
Log status marks paint beside literal text and never enter copied journals.
Preserve user Unicode in sketches and serial/terminal input/output.
Verify `direct/verify_svg_icons.py` and `--native-tk`, plus theme, panel, build,
setup, downloader and editor fixtures. Windows Qt ranges and native Ubuntu at
100/125/150/175/200% scale need those hosts (no CI); Linux mocks are not Windows execution.

## Native browser material

Reserve the full native request height of SVG actions, which can exceed a font
line. Short vertical list/detail panes allocate complete reading/control minima
when both fit. Optional panel headings and rims yield first; keep saved fonts
and valid user sash positions. Check board controls at 200% and compact SVG
cards in the responsive and downloader appearance fixtures.

Follow the user-provided project selector reference for the Library & Board
Browser and direct-file downloader. Use a framed glass header, lit rounded rims
and directional reflections across the original four theme surface stops.
`GlassScene` supplies the shared backdrop; `GlassBody` and `GlassLabel` continue
their owner's material at the correct position so utility rows, captions and
detail groups do not acquire opaque dark rectangles. Preserve the reflection
direction through nested groups and scroll offsets. Use the resource palette's
native inset fields and neutral utility actions, with one accented Download
action. Remove empty link rows and repeated status badges.
Keep native rounded SVG buttons and notebook keyboard navigation. The shared
standard-library renderer serves Ubuntu and Windows; do not add blur, animation
or image-package requirements. Retain one large material cache per surface.
Continue the material through unused tab-strip space, unselected package rows
and rounded control corners. Keep each tab's unselected rounded border,
brighter hover rim and cyan selected rim/bottom accent consistent with the
workspace's monitor tabs. Retain actual native Notebook/Listbox geometry,
focus, pointer, scrolling and keyboard behavior beneath their static paint.
Native fields and selected rows retain readable fills and original callbacks.
Keep hover/focus updates confined to cached tab states; native rows and their
icon rail share one bounded paint. Native panels follow live resizing immediately,
while expensive static material rendering waits for the resize burst to finish.
Do not fake glass by reducing the entire
window's opacity. Setup keeps its existing material. On Ubuntu load bundled Montserrat
through process-local Fontconfig application fonts, without installing fonts or
rewriting user configuration. Keep rounded native fields, keyboard focus and
selection ink tied to the actual highlight after palette changes.
At narrow widths the header subtitle yields before saved
package fonts or the last complete detail line. Check all three palettes at
100–200% with `direct/verify_package_browser.py`, without live catalogs or hardware.
Exercise status updates, scrolling, theme changes and closing with queued work;
none may produce callback warnings or errors.

## MCU Flasher workspace contract

The attached editor and monitor/tool stack stays in a left column with OpenCode
on the right, including compact and portrait windows. Do not stack OpenCode below
the workspace. Project changes never reveal a hidden assistant. Keep terminal
frame styles scoped so child labels cannot acquire nested rounded cards.
All application-owned combo dropdowns use the shared cached frosted popup scene,
rounded clipping and readable native hover/selection. Preserve keyboard selection,
scrolling, long-label access and monitor-edge bounds at 100–200% scale; include
Developer Access dropdowns while preserving its surrounding portal identity.
Compact Actions and Options use that same material with transparent body and
scroll viewport. Set translucent/frameless native flags before first show and
paint antialiased alpha corners; do not cut an opaque rectangle with a binary
mask or retain a native square shadow. Verify corner pixels as well as native
captures. Finish popup deletion before dispatching dialog actions. Settings
uses one owned window-modal `open()` and deletes on close; never retain hidden
settings pages or enter `exec()` from a popup click. Auto-Save delay has no spin
buttons or button hit areas; its native text editor must fit the full value and
caret with readable insets. Verify a normal mouse click, typing and saving in
every theme. Styled `NoButtons` alone can collapse the child editor to one pixel;
remove button subcontrols without losing the normal native edit layout.
Sample-viewer find controls must remain readable in all themes and
return focus without changing read-only source or its selected tab.

Measure toolbar candidates with their actual font, native margins, spacing and
mandatory action widths. In a real QMainWindow, require Project and Resources to
remain visible through shrink/grow, long project names and same-width theme
changes; inspect every ancestor and the native overflow extension. A QToolBar in
a plain vertical layout does not exercise native action overflow. Use actual
pane allocations for tool tabs and refresh after splitters/sidebars change them.
Keep chrome compact through spacing before reducing text or usable targets.
Use symmetric native action-toolbar insets so the bottom divider stays clear of
buttons through resizing, theme changes and short-window layouts.
Keep the title, build actions and project actions visibly separate groups: at
least `_BAR_GROUP_GAP` (12) logical pixels between them, counted in every
candidate's budget, so a crowded row picks a shorter title instead. Centre the
build actions in the window only while both gaps stay at `_BAR_GROUP_GAP_WIDE`
(48); a narrower window splits its spare width evenly, never 8 pixels on one side
and 30 on the other. Every action in the row carries its mark, including compact
Actions (`details`, distinct from the Controls Options sliders). In Controls'
two-row short layout (mode 4) both rows reach both edges: the port field spans
into the options' column and the upload speed sits flush right under the options
button, with column widths set outright rather than left to a spanning item.
Detach the existing action row and shortcuts with the editor, returning them
above Controls on attachment; board/port Controls stay in the main workspace.
Keep Ghost Sketch's temporary status clear. Explicit Save chooses an empty
permanent folder; show Save/Discard/Cancel before leaving, and preserve tab/undo
state through the locked save and model-path update.
Name the Terminal tabs and Assistant session in the window-owned confirmation,
including hidden sessions. Make Cancel the safe default for **Save and Reset
Sessions**. Include the session warning in project-switch and restart prompts.
Keep the Assistant hidden when it was hidden before the save.

Show the Assistant's interactive terminal as soon as xterm paints its first
frame. Keep its loading badge through the readiness check. Start the terminal
with the pane's dimensions and use the Project Terminal's scrollback, clipboard
and link behavior.

On Windows, put the install activity indicator beside progress text under the
agent list and keep Cancel reachable while work runs. Retire the indicator on
success, cancellation or failure. Change the running terminal font and grid
when Settings applies a new size. On every desktop OS, keep the review bar and
its toggle hidden throughout Auto Mode, including on conflicts and failed
decisions. Preserve pending reviews, editor buffers and AI Changes history.
Keep the toolbar cloud outline fixed while the arrow rises during an actual
Cloud Auto-Save push. Stop the owned motion when the push ends or the icon is
hidden, and show a static indicator for reduced motion.

Developer Access has its own neobrutalist identity on Windows and Ubuntu.
Use solid cream backdrops, white paper cards, thick black borders, hard offset
shadows and pink/yellow/blue accent fills throughout login, dashboard, ticket
forms, connection settings and recovery prompts. Preserve its original SVG
chip/circuit artwork. Workspace theme changes must retain this portal style;
glass primitives and gradients belong to the surrounding workspace and setup.
Anchor field captions and controls at the top of their shared grid row.
Category validation spans the classification group below the controls; it must
not stretch the adjacent severity/status field contents. Unbounded inline
feedback takes its complete wrapped height after native width/font changes;
bounded ticket reading areas retain their own scrollbar and shrinkable minimum.
Queue measuring-document changes after native style/resize dispatch. Verify
empty, success, warning and long failure messages in create/edit, login and
connection forms with `direct/verify_owner_tickets.py`. Run
`direct/verify_ui_layout.py` for native screens and all five scales; its logs and
captures must come from isolated fixtures, with no live setup or accounts.


For this application's Qt/Monaco UI, refine the existing smoked/frosted glass
palette and Montserrat navigation rather than introducing website sections.
Editor page, gutter and reading surfaces are smoked glass over the window's scene;
source tabs are pills on the same sheet, with the selected one a solid chip. Apply initial theme/font/resource
options before Monaco construction, and use quiet static loading feedback rather
than animation. Keep syntax contrast at least 4.5:1 on the chosen reading surface.
Keep board/port selection in Controls and keep the editor dominant; do not add
a target-board banner. Glass means a real scene behind every surface: an out-of-focus board in
the theme's own colors from `src/assets/glass/`, frosted under each sheet in `main/qt/glass.py`.
A gradient is not glass, and neither is a pane floating on a flat color or an opaque panel with a
sheen. Show the scene through reading surfaces too. Keep theme tokens, large rounded sheets with thin
lit rims, solid selected chips, keyboard focus and nothing leaving its sheet. Avoid compositor blur
and continuous animation on four/six-core devices. Preserve source-tab dirty
indicators, drag order and buffer identity. Capture compact/wide and dark/light
layouts, check native widget ownership, and verify only explicitly requested
dialogs, explicit Project actions or Detach Editor actions open additional windows.
Set main window minimum width to half the current monitor's work-area width,
capped at 960 logical pixels so very wide monitors can also tile in thirds;
allow wider resizing and maximization. Project selection asks whether to use
the current window or a separate sketch window; show full paths for running
projects. Keep the current project's buffers, focus and terminal sessions when
opening another window, and resolve unsaved changes before switching projects.
Carry the same palette into native setup and the PySide6 browser on every host.
Reflow folder, URL and version rows to the available width, with
static rounded rims and smoked reading surfaces. Cloud cards follow the scroll
viewport's resize, including gutter changes without a panel resize; coalesce
fits with an owned timer and stop it on disposal. Cloud host, viewport
and content remain transparent over the owning glass; synchronize the standalone
dialog backdrop on theme changes. Keep AI Review/History on one compact row with
optional metadata yielding before essential actions. Verify Glass, Frosted Light
and Solarized at 100/125/150/175/200% using isolated fixtures. Keep utility
screens focused on logs or package lists; advanced index URLs can be collapsed.
Setup uses the app's original circuit-chip mark and static glass reflections
with visible rims and depth. Keep a clean activity journal as the default,
technical installer output behind an explicit disclosure, and real package
progress in compact components. Retain readable surfaces in dark, light and
Solarized; reflections must not lower text contrast. Share the original vector
family with workspace actions. Preserve both journal views' reading state
through the native-to-Qt handoff; use no decorative animation or blur effects.
Make each setup stage a larger, bold header with a gap before the group and
indented results. Use static circuit dividers sized to the visible journal pane,
without inserting decorative glyphs into copied text. Preserve header markers
through native-to-Qt restoration and make failed-stage dividers follow red text.
Setup SVG status marks follow their own text fragment's ink and first rendered
line height. Leave blank separators clear; validate heading/result alignment
after wrapping, scrolling and restoration on both native hosts at five scales.
Derive setup reading inks against gradient/reflection bounds and selection
surfaces, retaining semantic hues and at least 4.5:1 contrast. Keep the shared
workspace palette and static glass geometry intact.
Keep the editor and every workspace tool pane flush to the
available central area: outer content margins and pane borders stay zero.
Keep inner toolbar/control and reading padding, tab focus and splitter handles.
Preserve native Linux downloader focus through reflow without forcing focus over
another active client. Check selected-tab and button contrast in all three palettes, including after
a sleeping downloader is reopened. Coalesce static card redraws on resize.
Use Qt logical coordinates without multiplying by DPI or devicePixelRatio.
Reduce chrome spacing before reducing text.
Embedded Windows child windows use the host's native GetClientRect bounds;
SetWindowPos must not receive Qt logical dimensions. Monaco takes its actual
CSS viewport dimensions and refreshes after a DPR change without reloading
models. Check scales below 100% and fractional monitor transitions as well.
Preserve saved content fonts, reflow rows from their content budgets, and fit
complete window frames to the current monitor's work area. Check at 100–200%
scaling with `direct/verify_responsive.py`; couple physical resolution with the
scale and work-area reservation. Check rendered content fonts and text clipping,
including 175% and portrait screens; scroll short dialogs and details. Compact
setup chrome and package rows before spending the last two reading lines.
Reserve short-screen height for tool navigation and the tallest tool's controls,
so switching tools moves nothing. A selected or hover state never changes a tab's box,
weight or label position. On-screen motion can make people feel sick: keep loading
screens still, and name real steps rather than animating;
let scrollable output shrink before headers. Review every tool tab, not only
Build and Serial.

Approach this as the design lead at a design studio known for giving every client a distinct visual identity that is not mistaken for anyone else's. This client has already rejected proposals that felt cliché or templated, and is paying for a distinctive point of view: make deliberate, opinionated choices about palette, typography, and layout that are specific to this brief, and take aesthetic risk if justified.

## Ground your designs in the subject matter

If the brief does not identify what the product or subject matter is, identify it yourself before designing, and confirm with the client. You can come up with one concrete subject, the design's audience, and the design's primary job, as a proposal. If there's any information in your memory about the client's preferences or context about what they're building, use that as a hint. The subject's industry, subject matter, materials, and vernacular are where distinctive visual choices come from — a design for a toy for girls aged 8–11 will be very aesthetically different from a dashboard for financial analysts. Build with the brief's real content and subject matter throughout.

## Design principles

For web designs, the hero is the first thing viewers will see. Open with the most characteristic thing in the subject's world, in the form that is most appropriate: a headline, an image, an animation, a live demo, an interactive moment, or other treatments. Be deliberate with your choice: a big number with a small label, supporting stats, and a gradient accent is the default treatment, so only use it if that's truly the best option.

Typography carries the personality of the page. You don't need a different typeface for display or headline text and body content: use one family or two, and if two, make them clearly distinct.

Choose your typefaces deliberately, not the default families you would reach for on any other project, and set a clear type scale following the default guidance of The Elements of Typographic Style with intentional weights, widths, and spacing. When type is used as a headline or visual element, use the type treatment itself as an active part of the design, not a neutral delivery vehicle for the content.

Default to line lengths of less than 80 characters. Serif typefaces can have slightly longer line lengths; give serif body text slightly more line-height than a sans-serif.

Avoid these default typographic treatments; they are the commonest tells of a generated page:
- Accenting just a single word or phrase in a headline, like putting one word in italic/bold or a different color.
- Using all caps for labels.
- Adding unnecessary typographic labels above content.

Visual structure is information. Structural devices like outlines, borders, numbering, eyebrows, dividers, labels, etc., encode useful information about the content rather than decorate it. Many generic designs use numbered markers (01 / 02 / 03), but that's only appropriate if the content actually is a sequence — like a stepped process or a timeline. Before adding numbered markers, check the content really is a sequence.

Use non-user-triggered motion sparingly and deliberately, only to draw attention. A single orchestrated moment — one page-load sequence or one reveal — lands better than scattered effects; fade-and-slide-up entrances on each section and hover transitions on every card are the generic default and read as AI-generated. Motion that answers a person's action (opening, expanding, confirming) is welcome when it shows what changed.

Consider written content carefully. Often a design brief may not contain real content, and it's up to you to come up with copy and placeholder content. Copy can make a design feel as templated as the design itself. See the below section on writing for more guidance.

## Process: plan, review against the brief, build, critique

For calibration, AI-generated design right now clusters around some traits:
1. a warm cream background (near #F4F1EA) with a high-contrast serif display and a terracotta or warm-clay accent (often near #D97757 — Anthropic's own Claude-interaction accent, so on a user's brief it reads as a tell);
2. a near-black background with a single bright acid-green or vermilion accent;
3. a broadsheet-style layout with hairline rules, zero border-radius, and dense newspaper-like columns;
4. the SaaS-card kit: content chopped into identical rounded cards, one border-radius on everything regardless of hierarchy, the same soft grey shadow (rgba(0,0,0,.1)) under each, and gradient washes as decoration;
5. template chrome that appears whatever the subject: a tracked-out ALL-CAPS eyebrow label above every heading; meta strings joined with middle dots ('A · B · C'); labels built as 'WORD — fragment' with a spaced em dash; tinted near-black (#0B0B0B, #111) standing in for black; a monospace face for small data labels; a '→' appended to link and button text.

All traits are legitimate for some briefs, but they are defaults rather than choices, and they appear regardless of subject. Where the brief pins down a visual direction, follow it exactly — the brief's own words always win, including when it asks for one of these looks. Where it leaves an axis free, don't spend that freedom on one of these defaults. As with a hired human designer, there's often a careful balance between doing what you're good at and taking each project as a chance to experiment and learn.

Work in two passes. First, brainstorm a short design plan based on the client's design brief: create a compact token system with color, type, layout, and principles.
- Color: describe the core base palette as 4–6 named hex values.
- Type: the typefaces and their roles.
- Layout: a layout concept, using one-sentence prose descriptions and ASCII wireframes to ideate and compare. Include alignment guidance; should the content be left aligned, center aligned, justified?
- Principles: the high-level guidance for what makes this page unique.

Then review that plan against the brief before building: if any part of it reads like the generic default you would produce for any similar page (work through a similar prompt to see if you arrive somewhere similar) rather than a choice made for this specific brief — revise that part, say what you changed and why. Only after you've confirmed the relative uniqueness of your design plan should you start to write the code, following the revised plan.

When writing the code, be careful of structuring your CSS selector specificities. It's easy to generate CSS classes that cancel each other out (especially with a type-based selector like .section and an element-based selector like .cta). This can happen often with padding/margin between sections.

## Restraint and self-critique

Spend your boldness in one place. Let one element be the memorable thing, keep everything around it quiet and disciplined, and cut any decoration that does not serve the brief. Build to a quality floor without announcing it: responsive down to mobile, visible keyboard focus, reduced motion respected, visually accessible, harmonious color palettes. Critique your own work as you build, taking screenshots to review if your environment supports it — a picture is worth 1000 tokens. Consider Chanel's advice: before leaving the house, take a look in the mirror and remove one accessory. Human creatives have memory and always try to do something new, so if you have a space to quickly jot down notes about what you've tried, it can help you in future passes.

## More on writing in design

Words appear in a design for one reason: to make it easier to understand and use. They are design content, not decoration. Bring the same intentionality and minimalism to copywriting that you would bring to spacing and color. Before writing anything, ask what the design needs to say, and how it can best be said to help the person navigate the experience.

Write from the end user's perspective. Name things by what users will understand in simple language, not by how the system is built. A user manages notifications, not webhook config. Describe what something is or does in plain terms rather than selling it. Being specific and legible to new users is always better than being clever.

Use active voice as default. A CTA says exactly what happens when it is used: "Save changes," not "Submit." An action keeps the same name through the whole flow, so the button that says "Publish" produces a toast that says "Published." The vocabulary of an interface is the signposting for someone navigating the product. Cohesion and consistency are how people learn their way around.

Treat failure and emptiness as moments for direction, not mood. Explain what went wrong and how to fix it, in the interface's voice rather than a person's. Errors don't apologize, and they are never vague about what happened. An empty screen is an invitation to act.

Keep the tone conversational: plain verbs, sentence case, no filler, with tone matched to the brand and the audience. Let each written element do exactly one job.
