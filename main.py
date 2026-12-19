import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import importlib
import sys
import os
import re

from converters.lnm.script import resolve_target_layer


class ConverterApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Marine Data Vector Converter")
        self.root.geometry("650x450")
        self.root.minsize(580, 380)

        self.pipeline_modes = {
            "S-57 Maritime Charts (ENC)": "converters.s57.script",
            "USCG Light Lists (GeoJSON)": "converters.lightlist.script",
            "Local Notice to Mariners (LNM GeoJSON)": "converters.lnm.script",
            "NOAA ENC Product Catalog (ISO 19115 XML)": "converters.enccatalog.script",
        }
        self.setup_ui()

    def setup_ui(self):
        style = ttk.Style()
        style.theme_use("vista" if sys.platform == "win32" else "clam")

        main_frame = ttk.Frame(self.root, padding="15")
        main_frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(main_frame, text="Pipeline Data Mode:", font=("Arial", 10, "bold")).grid(
            row=0, column=0, sticky=tk.W, pady=5
        )

        self.mode_var = tk.StringVar()
        self.mode_dropdown = ttk.Combobox(
            main_frame,
            textvariable=self.mode_var,
            values=list(self.pipeline_modes.keys()),
            state="readonly",
            width=45,
        )
        self.mode_dropdown.grid(row=0, column=1, columnspan=2, sticky=tk.W, pady=5)
        self.mode_dropdown.current(0)
        self.mode_dropdown.bind("<<ComboboxSelected>>", lambda e: self.update_target_path())

        ttk.Separator(main_frame, orient="horizontal").grid(
            row=1, column=0, columnspan=3, sticky="ew", pady=10
        )

        ttk.Label(main_frame, text="Input File Source:").grid(row=2, column=0, sticky=tk.W, pady=5)

        self.input_var = tk.StringVar()
        self.input_entry = ttk.Entry(main_frame, textvariable=self.input_var, width=50)
        self.input_entry.grid(row=2, column=1, sticky=tk.EW, pady=5)
        self.input_entry.bind("<KeyRelease>", lambda e: self.update_target_path())

        ttk.Button(main_frame, text="Browse...", command=self.browse_input).grid(
            row=2, column=2, padx=5, pady=5
        )

        ttk.Label(main_frame, text="Generated Pipeline Output:").grid(
            row=3, column=0, sticky=tk.W, pady=5
        )

        self.output_var = tk.StringVar()
        self.output_entry = ttk.Entry(
            main_frame, textvariable=self.output_var, width=50, state="readonly"
        )
        self.output_entry.grid(row=3, column=1, sticky=tk.EW, pady=5)

        ttk.Button(main_frame, text="Base Output Dir...", command=self.browse_output_root).grid(
            row=3, column=2, padx=5, pady=5
        )

        main_frame.columnconfigure(1, weight=1)

        ttk.Label(main_frame, text="Pipeline Terminal Log:").grid(
            row=4, column=0, sticky=tk.W, pady=(15, 2)
        )

        self.log_text = tk.Text(
            main_frame,
            height=8,
            width=60,
            bg="#1e1e1e",
            fg="#d4d4d4",
            font=("Consolas", 9),
            wrap=tk.WORD,
        )
        self.log_text.grid(row=5, column=0, columnspan=3, sticky=tk.NSEW, pady=5)

        main_frame.rowconfigure(5, weight=1)

        self.run_btn = ttk.Button(
            main_frame,
            text="🚀 Execute GeoParquet Pipeline",
            command=self.start_pipeline_thread,
        )
        self.run_btn.grid(row=6, column=0, columnspan=3, pady=(15, 5), ipady=5, sticky=tk.EW)

        self.base_output_dir = "C:/projects/python/tangent-etl/data/output"

    def log(self, message):
        self.root.after(0, self._safe_log, message)

    def _safe_log(self, message):
        self.log_text.insert(tk.END, f"{message}\n")
        self.log_text.see(tk.END)

    def update_target_path(self):
        input_path = self.input_var.get()
        if not input_path:
            return

        mode = self.mode_var.get()
        filename = os.path.basename(input_path)
        base_name, _ = os.path.splitext(filename)

        if "S-57" in mode:
            calculated_path = os.path.join(self.base_output_dir, "enc", "s57").replace("\\", "/")
        elif "Light Lists" in mode:
            ll_match = re.search(r"District\s+(\d+)_(\d+)", base_name, re.IGNORECASE)
            if ll_match:
                dist_num = f"D{int(ll_match.group(1)):02d}"
                part_num = ll_match.group(2)
                calculated_path = os.path.join(
                    self.base_output_dir,
                    "lightlist",
                    "layer=LIGHTLIST",
                    f"district={dist_num}",
                    f"part={part_num}",
                    "data.parquet",
                )
            else:
                calculated_path = os.path.join(
                    self.base_output_dir,
                    "lightlist",
                    "layer=LIGHTLIST",
                    f"file={base_name}",
                    "data.parquet",
                )
        elif "ENC Product Catalog" in mode:
            calculated_path = os.path.join(
                self.base_output_dir, "enccatalog", "enc_catalog.parquet"
            ).replace("\\", "/")
        else:
            layer_clean = resolve_target_layer(filename)
            calculated_path = os.path.join(
                self.base_output_dir, "lnm", f"layer={layer_clean}", "data.parquet"
            ).replace("\\", "/")

        self.output_var.set(calculated_path)

    def browse_input(self):
        mode = self.mode_var.get()
        if "S-57" in mode:
            file_types = [("S-57 Charts", "*.000")]
        elif "ENC Product Catalog" in mode:
            file_types = [("ISO 19115 Catalog XML", "*.xml")]
        else:
            file_types = [("GeoJSON Spatial Data", "*.geojson;*.json")]
        file_types.append(("All Vector Files", "*.*"))

        path = filedialog.askopenfilename(
            title=f"Select Input Source ({mode})", filetypes=file_types
        )
        if path:
            self.input_var.set(path)
            self.update_target_path()

    def browse_output_root(self):
        path = filedialog.askdirectory(title="Select System Base Target Data Repository Root")
        if path:
            self.base_output_dir = path
            self.update_target_path()

    def start_pipeline_thread(self):
        in_p = self.input_var.get()
        out_p = self.output_var.get()

        if not in_p or not out_p:
            messagebox.showerror(
                "Execution Aborted", "An input vector file data track source is required."
            )
            return

        self.run_btn.config(state="disabled")
        self.log_text.delete("1.0", tk.END)

        threading.Thread(target=self.run_conversion, args=(in_p, out_p), daemon=True).start()

    def run_conversion(self, input_path, output_path):
        try:
            mode = self.mode_var.get()
            module_name = self.pipeline_modes[mode]

            self.log(f"🔄 Launching dedicated engine driver context: {module_name}...")
            converter_module = importlib.import_module(module_name)
            converter_module.convert(input_path, output_path, status_callback=self.log)

            self.root.after(
                0,
                lambda: messagebox.showinfo(
                    "Success Pipeline Run", f"Data formatted and deployed to:\n{output_path}"
                ),
            )
        except Exception as e:
            self.log(f"❌ Critical Core Processing Fault:\n{str(e)}")
            self.root.after(
                0,
                lambda err=e: messagebox.showerror(
                    "Pipeline Failure", f"Processing exception encountered:\n{err}"
                ),
            )
        finally:
            self.root.after(0, lambda: self.run_btn.config(state="normal"))


if __name__ == "__main__":
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    root = tk.Tk()
    app = ConverterApp(root)
    root.mainloop()