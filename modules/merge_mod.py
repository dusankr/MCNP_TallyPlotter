"""Tkinter adapters for the shared tally merge workflows."""

from tkinter import messagebox

from modules import config_mod, read_mod, settings_mod
from tallyplotter.core.merge import merge_tallies
from tallyplotter.io.merge_output import (
    save_batch_merge, save_batch_merged_tallies, save_merged_tally,
)


def batch_merge_tallies(directory):
    """Merge compatible groups from the currently loaded Tkinter tallies."""
    return save_batch_merge(config_mod.tallies, directory)


def merge_selected_tallies(treeview, normalize_by_nps=False):
    """Main-window button action; validation failures never create a file."""
    selected = list(treeview.get_checked())
    try:
        named_tallies = [(key, config_mod.tallies[key]) for key in selected]
        output, merged = save_merged_tally(named_tallies, config_mod.plot_settings['work_dir_path'],
                                          normalize_by_nps=normalize_by_nps)
    except (ValueError, OverflowError, KeyError) as exc:
        messagebox.showwarning('Cannot merge tallies', str(exc))
        return
    except FileExistsError as exc:
        messagebox.showwarning('Merged file already exists',
                               f'The merged file already exists and was not overwritten:\n{exc.filename}')
        return
    except OSError as exc:
        messagebox.showerror('Could not save merged tally', str(exc))
        return

    key = f'{output.stem}_{merged.tally_num}'
    config_mod.tallies[key] = merged
    config_mod.output_files.append(output)
    settings_mod.readsave_legend()
    read_mod.refresh_tally_tree(treeview)
    treeview.change_state(key, 'checked')
    treeview.see(key)
    messagebox.showinfo('Tallies merged', f'Merged {len(selected)} tallies.\nSaved to:\n{output}')


def batch_merge_all_tallies(treeview):
    """Main-window batch action for the non-normalized source-sum merge mode."""
    try:
        output, completed, unmatched, skipped_merged, failures = batch_merge_tallies(
            config_mod.plot_settings['work_dir_path']
        )
    except OSError as exc:
        messagebox.showerror('Could not batch merge tallies', str(exc))
        return

    if not completed:
        details = []
        if unmatched:
            details.append(f'{unmatched} tally or tallies had no compatible partner.')
        if skipped_merged:
            details.append(f'{skipped_merged} previous merged result(s) were excluded.')
        if failures:
            details.extend(failures)
        messagebox.showwarning('No tallies merged', '\n'.join(details) or
                               'No compatible group of at least two tallies was found.')
        return

    merged_keys = []
    for entry in completed:
        merged = entry['merged']
        # Batch files tag even ordinary tally blocks as cell_1 so they reload
        # with a unique key beside cell/surface-item groups.
        item_suffix = f'_{entry["item"] or "cell_1"}'
        key = f'{output.stem}_{merged.tally_num}{item_suffix}'
        config_mod.tallies[key] = merged
        merged_keys.append(key)
    config_mod.output_files.append(output)
    settings_mod.readsave_legend()
    read_mod.refresh_tally_tree(treeview)
    for key in merged_keys:
        treeview.change_state(key, 'checked')
        treeview.see(key)

    message = f'Merged {len(completed)} compatible group(s).\nSaved file:\n{output}'
    if unmatched:
        message += f'\n\nSkipped {unmatched} tally or tallies without a compatible partner.'
    if skipped_merged:
        message += f'\nSkipped {skipped_merged} previously merged result(s).'
    if failures:
        message += '\n\nGroups not merged:\n' + '\n'.join(failures)
    messagebox.showinfo('Batch merge complete', message)
