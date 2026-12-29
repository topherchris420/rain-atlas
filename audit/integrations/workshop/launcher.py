"""Optional local launcher for the review preview."""
import io
from contextlib import redirect_stderr
import preview


def generate(paired, comparison, output, page, xml, synthetic, paired_hash="", comparison_hash="", pytest_hash=""):
    if not all((paired, comparison, output)):
        return False, "Choose both inputs and a new HTML output."
    if len(page) > 9 or not page.isascii() or not page.isdecimal() or int(page) < 1:
        return False, "Queue page must be a positive whole number of at most 9 digits."
    args = ["--queue-page", page]
    if xml:
        args.append("--pytest-xml=" + xml)
    for flag, value in (("--expect-paired-sha256", paired_hash),
                        ("--expect-comparison-sha256", comparison_hash),
                        ("--expect-pytest-sha256", pytest_hash)):
        if value.strip():
            args.append(flag + "=" + value.strip())
    if synthetic:
        args.append("--synthetic-demo")
    args += ["--", paired, comparison, output]
    error = io.StringIO()
    with redirect_stderr(error):
        status = preview.main(args)
    if status:
        return False, error.getvalue().strip() or "Preview failed."
    return True, "Created a new HTML preview. Inputs remain unverified."


def generate_demo(output):
    from pathlib import Path
    fixtures = Path(__file__).resolve().parent / "fixtures"
    return generate(str(fixtures / "atlas-synthetic-paired.csv"),
                    str(fixtures / "eaiv-synthetic-comparison.json"),
                    output, "1", "", True)


def main():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    import tkinter.font as tkfont
    base_font = tkfont.nametofont("TkDefaultFont").copy()
    if base_font.cget("size") > 0:
        base_font.configure(size=max(11, base_font.cget("size")))
    ttk.Style().configure(".", font=base_font)

    root.title("Review preview")
    frame = ttk.Frame(root, padding=16)
    frame.grid(sticky="nsew")
    root.columnconfigure(0, weight=1)
    frame.columnconfigure(1, weight=1)
    paired = tk.StringVar()
    comparison = tk.StringVar()
    output = tk.StringVar()
    xml = tk.StringVar()
    page = tk.StringVar(value="1")
    synthetic = tk.BooleanVar(value=False)

    ttk.Label(frame, text="Create a local review preview", font=("TkDefaultFont", 14, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Label(frame, text="Inputs remain unverified and are not bound to a build. Inputs are read locally; no files are sent and the output is not opened automatically.", wraplength=650).grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 12))

    def pick(var, save=False):
        if save:
            path = filedialog.asksaveasfilename(parent=root, title="Choose a new HTML output", defaultextension=".html", confirmoverwrite=False)
        else:
            path = filedialog.askopenfilename(parent=root)
        if path:
            var.set(path)

    def field(row, label, var, save=False):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(frame, textvariable=var, width=50).grid(row=row, column=1, sticky="ew", pady=4)
        ttk.Button(frame, text="Browse...", command=lambda: pick(var, save)).grid(row=row, column=2, padx=(8, 0), pady=4)

    field(2, "ATLAS paired CSV *", paired)
    field(3, "EAIV comparison JSON *", comparison)
    field(4, "New HTML output *", output, True)
    field(5, "Pytest XML (optional)", xml)
    ttk.Label(frame, text="Queue page").grid(row=6, column=0, sticky="w", pady=4)
    ttk.Entry(frame, textvariable=page, width=10).grid(row=6, column=1, sticky="w", pady=4)
    ttk.Checkbutton(frame, text="Label as synthetic demo", variable=synthetic).grid(row=7, column=0, columnspan=3, sticky="w", pady=4)
    ttk.Label(frame, text="* Required. Output must not already exist.").grid(row=8, column=0, columnspan=3, sticky="w", pady=(4, 8))

    checks = [tk.StringVar() for _ in range(3)]
    hash_frame = ttk.LabelFrame(frame, text="Expected SHA-256 (optional)", padding=8)
    hash_frame.columnconfigure(1, weight=1)
    ttk.Label(hash_frame, text="Use independently supplied values. A match does not authenticate them or prove a shared build.",
              wraplength=500).grid(row=0, column=0, columnspan=2, sticky="w")
    entries = []
    for i, (label, var) in enumerate(zip(("ATLAS CSV", "EAIV JSON", "Pytest XML"), checks), 1):
        ttk.Label(hash_frame, text=label).grid(row=i, column=0, sticky="w", padx=(0, 8))
        entry = ttk.Entry(hash_frame, textvariable=var, width=50)
        entry.grid(row=i, column=1, sticky="ew", pady=2)
        entries.append(entry)

    def show_hashes():
        hash_frame.grid(row=10, column=0, columnspan=3, sticky="ew", pady=4)
        checks_button.grid_remove()
        entries[0].focus_set()

    checks_button = ttk.Button(frame, text="Add expected SHA-256 checks (optional)", command=show_hashes)
    checks_button.grid(row=9, column=0, columnspan=3, sticky="w")

    def create():
        ok, message = generate(paired.get(), comparison.get(), output.get(), page.get(), xml.get(),
                               synthetic.get(), *(v.get() for v in checks))
        notify = messagebox.showinfo if ok else messagebox.showerror
        notify("Preview created" if ok else "Preview not created", message, parent=root)

    def create_demo():
        target = filedialog.asksaveasfilename(parent=root, title="Choose a new demo HTML file",
                                              defaultextension=".html", filetypes=[("HTML", "*.html")],
                                              confirmoverwrite=False)
        if not target:
            return
        ok, message = generate_demo(target)
        if ok:
            messagebox.showinfo("Synthetic demo created", "Open the saved HTML file to explore the hypothetical examples.", parent=root)
        else:
            messagebox.showerror("Demo not created", message, parent=root)

    ttk.Button(frame, text="Create preview", command=create).grid(row=11, column=0, columnspan=3, sticky="w")
    ttk.Button(frame, text="Create synthetic demo...", command=create_demo).grid(row=12, column=0, columnspan=3, sticky="w", pady=(4, 0))
    root.mainloop()


if __name__ == "__main__":
    main()
