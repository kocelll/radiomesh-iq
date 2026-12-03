"""Keep receiver actions consistent while a worker starts, runs and stops."""
def sync_controls(root, thread, stop, *, busy=False):
    buttons = getattr(root, '_receiver_buttons', None)
    if buttons is None:
        buttons = []
        def visit(widget):
            for child in widget.winfo_children():
                if child.winfo_class() == 'Toplevel':continue
                if child.winfo_class() == 'TButton':
                    label = str(child.cget('text'))
                    if label in ('Start', 'Start na żywo', 'Start odbioru', 'Stop', 'Stop odbioru',
                                 'Otwórz WAV', 'Otwórz nagranie / AVR'):
                        buttons.append((child, label))
                visit(child)
        visit(root)
        root._receiver_buttons = buttons
    running = bool(thread and thread.is_alive())
    for button, label in buttons:
        enabled = (running and not stop.is_set()) if label.startswith('Stop') else not (running or busy)
        button.state(['!disabled'] if enabled else ['disabled'])
