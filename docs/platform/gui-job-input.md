# Private stdin for GUI actions

`job_run_argv_input` copies at most 4096 bytes into a fresh child stdin pipe before returning. Input is never placed
in arguments, environment variables, job traces or a resident buffer; EOF is explicit. The same asynchronous job
runner supplies output, deadlines, cancellation and Home behaviour. Invalid input fails before a process starts, and an
error callback may start another action at once. Both pipe ends are moved above descriptor 2 before the child's
redirection, so a child started with all three standard descriptors closed cannot have its input pipe overwritten.

Wi-Fi Connect uses it with exact arguments and the password line, and clears its temporary copy
([wifi-saved-networks.md](wifi-saved-networks.md)). Association completes across Home; a completion can close only its
own editor and never dismisses another app or an incoming call. A partial storage success (exit 3) shows "Settings
sync failed" without a retry or a false failure. Back while busy uses the shared In progress state.

Tests (ARM fixtures, under qemu and on the phone): maximum, empty and binary input; EOF; copying before the caller
changes its buffer; invalid bounds and arguments; reused standard descriptor numbers (one or all three closed); pipe
failure recovery; cancellation; descriptor cleanup; traces free of credentials; Home and incoming-call interruption of
Wi-Fi and partial success. No real password is used by the fixtures.
