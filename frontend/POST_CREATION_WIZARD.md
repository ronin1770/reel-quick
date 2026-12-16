# Post Creation Wizard Step 1

The frontend uses a `PostCreationWizardProvider` in `/post-wizard/layout.tsx`. Its in-memory state survives navigation between Step 1 and the registered Step 2 placeholder while the wizard layout stays mounted. Refresh persistence is outside this step's scope.

The supported font identifiers are `FreeSans`, `FreeSerif`, `FreeMono`, `DejaVuSans`, and `DejaVuSerif`. These are the exact strings passed to the current MoviePy `TextClip(font=...)` renderer. Each was verified in the project Python environment by constructing a caption clip using the identifier, 24 px text and `#FFFFFF`. Names with spaces such as `DejaVu Sans` failed that check. Availability depends on installed system fonts, so deployment images must provide these fonts before a future render integration uses this configuration.

Font size choices are 24, 32, 40, 48, 64 and 72 px. Colors are White `#FFFFFF`, Black `#000000`, Yellow `#FFFF00`, Red `#FF0000` and Cyan `#00FFFF`. These sizes and colors are initial UI choices; output rendering has not been validated for them.

Trimmed text limits are 120 characters for Hook Title, 300 for Hook Short Description and 80 for Watermark. The title is required. Validation and saved state trim leading and trailing whitespace. Dropdown values are checked against the centrally defined lists before navigation.

Run the validation, component and navigation tests with `npm test` from `frontend`. Build and lint use the scripts in `frontend/package.json`.
