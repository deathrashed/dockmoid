# Dockmoid desktop design guide

Dockmoid is a wide desktop workspace for container operations. Blue marks actions and selection. Service states and resource meters keep their own colors and labels.

## Visual tokens

| Role | Dark | Light |
| --- | --- | --- |
| Window and output viewer | Shark `#252525` | Romance `#fefefe` |
| Cards, menus and table headers | `#303030` | `#f6f6f6` |
| Sidebar, inspector and alternating rows | `#2b2b2b` | `#f6f6f6` |
| Input fields | `#202020` | Romance |
| Raised buttons | Masala `#3e3e3e` | `#ededed` |
| Dividers | Masala | Quill Gray `#d3d3d3` |
| Disabled text | `#999999` | `#696969` |
| Body text | Romance | Shark |
| Supporting text | Shady Lady `#a6a6a6` | Chicago `#5d5d5d` |
| Field outlines and scroll handles | Gray `#818181` | Gray |
| Primary action | Blue Ribbon `#2560ff` with Romance text | Same |
| Primary hover | Royal Blue `#4a7aff` with Black text | Same |
| Links and field focus | Jordy Blue `#8fadff` | Blue Ribbon darkened with Qt `darker(120)` to `#1f50d4` |
| Selected fill | 25% Blue Ribbon over Shark `#25345c` | Hawkes Blue `#d2deff` |
| Active tab, menu bar and tool underline | Cornflower Blue `#6f96ff` | Blue Ribbon |
| Created pill text | Perano `#b0c5ff` | Darkened Blue Ribbon |

Tabs and inline tools reserve a 2 px bottom edge for selection. Keyboard focus marks the other edges without moving content. Tab placement belongs to the screen. Popup menus use a contrasting fill for the active command. Light links need the darker shade to reach 4.5:1 on Hawkes Blue. Pressed primary buttons use that shade with Romance text and icons.

Inventory uses green for running, red for stopped or failed, blue for created and amber for attention. Symbols and state names distinguish these states. CPU uses cyan and RAM uses purple.

System appearance restores desktop surfaces when they match the platform scheme. Explicit light and dark modes use the fixed colors above. Extend the shared palette in `dockmoid_app/theme.py` for new roles.

## Layout and type

Import logical pixel values from `dockmoid_app.theme`. Qt handles display scaling. Use the desktop font and let size hints grow with it.

| Constant | Logical px | Use |
| --- | ---: | --- |
| `TIGHT` | 4 | Within a label and value pair |
| `GAP` | 8 | Between controls or rows of related content |
| `PAGE` | 12 | Outer margin for forms and empty states |
| `SECTION` | 16 | Between independent groups |
| `ROW` | 26 | Minimum action height and compact table row target |

Set `QLabel` object names before polish. Use `pageTitle` once per page, `sectionTitle` for a group heading, `caption` for a smaller field name, `value` for the prominent reading and `muted` for a full-size hint. Use `status` for a current result and `banner` for a message that needs attention. Always name the state in text.

## Shared components

- Use `QFrame` names `toolbar` and `footer` for a single inner divider. Name inline `QToolButton` actions `tool`. Supply an accessible name and a focusable native control. Checked tools keep a blue underline.
- Place `QTableView` directly against the workspace edges with zero outer margins. The theme removes the grid and frame and enables alternating rows. The view owns column sizing and row density. Allow at least the font height plus cell padding when choosing a row size.
- Name the side `QFrame` `inspector`. Stack `Section(title, parent=None, *, expanded=True)` with zero spacing. Each section owns its separator and `QToolButton` named `sectionHeader`. Add widgets or layouts to `section.body`, a `QVBoxLayout`. Use `section.toggle.setChecked(False)` to collapse and `section.toggle.toggled` to observe changes. Space and click toggle the body without rebuilding it.
- Use `QPlainTextEdit` named `viewer` for selectable, scrollable output. The theme sets read-only on polish. Set read-only at construction too when required before display. The caller owns the accessible name, content, wrapping and fixed-width font.
- Use `Card` for related form controls. It supplies a 4 px inset and a neutral surface. `EmptyState(title, detail)` wraps selectable plain text and hides an empty detail. Update `title` and `detail` with `setText()`.
- Use `ActionButton(text, parent=None, primary=False)` for operations. Reserve primary blue for the main action. Call `set_availability(False, reason)` to remove emphasis and expose the reason through help and accessibility. Keep a visible explanation nearby. Confirm destructive actions with the exact target.
- Use `Pill` beside the service name and update it with `set_state()`.

## Interaction rules

- Keep the main window useful at wide sizes. Do not constrain pages to the plasmoid's panel geometry.
- Keep engine work asynchronous so controls remain responsive.
- Disabled actions expose their reason in the button tooltip and the visible action explanation.
- Keyboard users can focus search with `Ctrl+F`, refresh with `F5`, and reach all page controls in tab order.
- The tray popup is a compact status surface. The main window remains the place for inspection and multi-step actions.
- Appearance, background behavior, login startup, and minimized startup are independent settings.

## Desktop integration reference

Quickview demonstrates palette-aware styling, a painted tray icon, native `QMenu` actions, and tolerance for unavailable DBus behavior. Dockmoid uses the first three patterns where they fit and keeps its app usable without KDE-specific DBus calls. The tray is optional. The window remains available when a desktop does not expose a usable tray.
