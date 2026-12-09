# e-Stamp prototype (Windows 7 / Python 3.8)

## Install (once)
1. Install **Python 3.8.x (32 or 64-bit)** from python.org. It is the last Python that runs on Windows 7 SP1.
   Tick "Add Python to PATH" and keep "tcl/tk" selected (default).
2. Open Command Prompt in this folder and run:  `pip install -r requirements.txt`
3. Run `selftest.py` (optional engine check), then double-click `run_estamp.bat`.

All libraries are free (pypdf = BSD, reportlab = BSD, Pillow = HPND).

## Tabs
- **Stamp_Designer** - shape, text, font, colour, size, line width, angle; save by name; import a scan of your physical stamp (stamped on white paper) or upload a ready image as a stamp. Four GMP starter stamps are created on first run (Controlled, Uncontrolled, Master, Authorized Copy).
- **Stamp_Doc** - add many PDFs, pick a stamp, resize it with Size (%) (text and borders scale together), fixed position (7 presets + margin) or free (click on page), page range, optional date / user name / copy no. inside the stamp, printable or non-printable output, save folder. Originals are never modified; output must be a different file.
- **Sequences** - one workbook PDF, start number, number of sets (end number is calculated), prefix / digits / suffix format, 6 positions. All sets are combined in one PDF.
- **Batch Sequences** - many workbook PDFs, each numbered independently with its own start and end number (for example A 0001/26-0005/26, B 0003/26-0007/26, C 0001/26-0010/26), one output per file, optional combined PDF.
- **Merge_Edit** - add any number of PDFs, reorder them and merge into one. For each file (and again for the merged result) choose **Remove these pages** or **Keep only these pages**, then type the pages: specific (`2,5-7`), ranges (`3-end`), `odd` or `even`. One file only = just remove or keep pages. Originals are never changed.

## Notes
- Non-printable uses PDF permissions (honoured by Adobe Reader, Edge, Chrome and most viewers, not by every tool). Screenshots cannot be blocked.
- A random owner password is shown in the log if you leave the field blank; keep it if you need to unlock the file later.
- Saved stamps live in the `stamps` folder next to the program; copy that folder to move stamps between PCs.
- The "Developed by" photo and caption come from `assets/developer.png` and the CAPTION line in `estamp_app.py`.

## Importing a physical (rubber) stamp
1. Stamp firmly on plain white paper and scan it (300 dpi, colour, no folds). A phone photo in good light also works.
2. Stamp_Designer > **Import scanned stamp...** and pick the scan.
3. Move **Threshold** until the white paper disappears but all ink stays (it starts at an automatic guess). Use **Trim scanner edges** for dark borders, **Clean small specks** for dust, **Rotate** if sideways.
4. Choose to keep the scanned ink colour or paint it a single colour, name the stamp, set its real width in mm and **Save stamp**.
5. The saved stamp appears in Stamp_Doc like any other. The page text underneath stays visible because the paper is transparent.
