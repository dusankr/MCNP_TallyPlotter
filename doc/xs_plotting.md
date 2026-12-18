# ENDF and ACE cross-section plotting

The Qt viewer already reads neutron ENDF-6 evaluations and continuous-energy
neutron ACE tables from a single file. The evaluated data uses supplied MF=3
cross-section tables. The ACE reader exposes reactions and temperatures available
in the selected tables. Both readers put energy on the plot's MeV axis and cross
sections on the secondary axis in barns.

## What the endf library provides

| API | What it provides |
| --- | --- |
| `endf.get_materials(path)` | Lists ENDF materials. MF=1/MT=451 supplies material metadata, including nuclide, sublibrary, and evaluation temperature. MF=3 provides reaction tables keyed by MT. |
| `endf.ace.get_tables(path)` | Lists ACE tables and exposes each table's identifier, temperature, and type. `IncidentNeutron.from_ace(table)` provides the available neutron reactions. |
| `Reaction.xs` | Maps temperature labels to microscopic cross-section functions. The API also exposes the MT, reaction Q value, products, and a flag for redundant reactions. |
| `Tabulated1D` | Provides energy and value arrays, interpolation laws, and breakpoints. Evaluating the function can preserve the file's interpolation when a curve needs resampling. |

The high-level ENDF reader exposes the evaluated table under a `0K` key. The
viewer should retain the evaluation metadata separately from an actual ACE table
temperature. Resonance reconstruction and Doppler broadening would be a separate
processing step. The library can resolve ACE file paths from an MCNP `xsdir`
index via `endf.ace.get_libraries_from_xsdir()`. The plotter currently opens the
ACE data files directly.

## Suggested next step

Keep the source file, nuclide, material or table ID, reaction MT, and temperature
as separate curve fields. Start with a selector that filters by those fields and
lets a plot keep selections from multiple files. Use distinct labels when the
same nuclide and reaction appear in several libraries. Compare total, elastic,
and capture for Al-27 using an evaluation and a matching processed ACE table.
Check energy units, reaction thresholds, and ENDF interpolation before adding
curve arithmetic. Keep quantities that are not measured in barns off the
cross-section axis, and distinguish summed reactions from their components.

- [endf 0.1.12 detailed usage](https://endf-python.readthedocs.io/en/stable/user/usage.html)
- [Tabulated1D interpolation](https://endf-python.readthedocs.io/en/stable/reference/generated/endf.Tabulated1D.html)
- [ACE file and xsdir helpers](https://endf-python.readthedocs.io/en/stable/reference/index.html#ace-file-interface)
