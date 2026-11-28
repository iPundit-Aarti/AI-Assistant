# 04: UX checklist

Use this list for every screen (task 5.1 for the UI kit, each UI task for its screens, task 12.2 for the final review). Tick each item in the pull request description.

## 1. Look

- [ ] Uses only semantic colour tokens (`--surface`, `--text`, `--accent`…). No raw hex values in app code.
- [ ] One accent colour. Danger, warning and success colours are used only for those meanings.
- [ ] No decorative gradients, glows, glass effects, sparkle or robot icons, or emoji in the interface.
- [ ] Type sizes come from the scale (24 / 18 / 15 / 13 px). At most three sizes on one screen.
- [ ] Spacing is on the 4 px grid. Related things are closer together than unrelated things.
- [ ] Borders separate areas; at most one shadow level (popovers and dialogs).
- [ ] Icons are lucide, 16 px or 20 px, the same stroke width everywhere, always with a text label or tooltip.
- [ ] Dark mode checked by eye: readable, no pure black (#000) backgrounds, no glowing accents.

## 2. Words

- [ ] Plain language. No jargon on user screens ("embedding", "chunk", "vector" appear only in admin detail pages, with an explanation).
- [ ] Buttons say what they do ("Add source", "Approve and index"), not "Submit" or "OK".
- [ ] Errors say what happened and what to do next ("Confluence rejected the token. Create a new API token and paste it here.").
- [ ] Long-running work says what's happening, with numbers when known ("Indexing 14 of 120 files").
- [ ] No exclamation marks, no "Oops", no fake enthusiasm.

## 3. States

- [ ] Empty state: says what this screen is for and offers the next step.
- [ ] Loading: skeletons that match the layout; any wait over 1 s shows text saying what's happening.
- [ ] Error: shown where the problem is, with a retry when it makes sense.
- [ ] Success: quiet confirmation (toast or inline), never a blocking dialog.
- [ ] Destructive actions: confirmation dialog stating exactly what will be deleted (with counts) and whether it can be undone.

## 4. Use

- [ ] Every action works with the keyboard alone; focus is always visible; Tab order follows the visual order.
- [ ] Dialogs trap focus and close with Escape; focus returns to where it was.
- [ ] Text contrast at least 4.5:1 (3:1 for large text and icons); checked with axe.
- [ ] Hit targets at least 32 × 32 px (44 × 44 on touch screens).
- [ ] Works at 360 px wide (chat and widget) and at 1280 px+ (portal tables).
- [ ] Respects "reduce motion"; animations are 150 ms or less, and never block input.
- [ ] Tables: sortable where useful, sticky header, filters remembered during the session.

## 5. Chat-specific

- [ ] Streaming text grows in place without the page jumping; scroll stays at the bottom unless the user scrolled up.
- [ ] Citations are visible but quiet; hover or focus shows the preview; the source panel opens without hiding the input.
- [ ] Stop is always reachable while streaming.
- [ ] The low-confidence hint and the handover offer are clear but not alarming.
- [ ] Attachments show name, size and a remove button before sending; images show a thumbnail.
- [ ] The widget matches the main chat exactly (same components), and nothing from the host page changes its look.
