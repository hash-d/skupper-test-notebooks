#!/usr/bin/env python3

import subprocess
import threading
import sys


def live_run(cmd, print_command="always", print_output="always"):
    """
    Execute a command and capture its output (stdout and stderr) separately.
    
    Args:
        cmd: Command string to execute
        print_command: When to print the command ("always", "error", "never")
        print_output: When to print the output ("always", "error", "never")
        
    Returns:
        tuple: (stdout, stderr, return_code)
    """
    # Print command if print_command is "always"
    if print_command == "always":
        print(f"$ {cmd}", flush=True)
    elif print_command == "no_heredoc":
        no_heredoc = cmd.split("<<")[0]
        print(f"$ {no_heredoc}", flush=True)
    
    # Execute the command with separate stdout and stderr
    process = subprocess.Popen(
        cmd,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1  # Line buffered
    )
    
    # Lists to store output
    stdout_lines = []
    stderr_lines = []
    combined_output = []  # For ordered output when print_output="error"
    
    # Lock for thread-safe access to combined_output
    output_lock = threading.Lock()
    
    # Function to read and print stdout
    def read_stdout():
        for line in process.stdout:
            if print_output == "always":
                print(line, end='', flush=True)
            stdout_lines.append(line)
            if print_output == "error":
                with output_lock:
                    combined_output.append(('stdout', line))
    
    # Function to read and print stderr
    def read_stderr():
        for line in process.stderr:
            if print_output == "always":
                print(line, end='', file=sys.stderr, flush=True)
            stderr_lines.append(line)
            if print_output == "error":
                with output_lock:
                    combined_output.append(('stderr', line))
    
    # Create threads to read both streams simultaneously
    stdout_thread = threading.Thread(target=read_stdout)
    stderr_thread = threading.Thread(target=read_stderr)
    
    # Start both threads
    stdout_thread.start()
    stderr_thread.start()
    
    # Wait for both threads to complete
    stdout_thread.join()
    stderr_thread.join()
    
    # Wait for process to complete
    process.wait()
    
    # Handle post-execution printing based on return code
    if process.returncode != 0:
        # Print command if print_command is "error"
        if print_command == "error":
            print(f"$ {cmd}", flush=True)
        
        # Print output if print_output is "error"
        if print_output == "error":
            for stream, line in combined_output:
                if stream == 'stdout':
                    print(line, end='', flush=True)
                else:
                    print(line, end='', file=sys.stderr, flush=True)
            print ("$") # feedback that the command finished

    if print_output == "always":
        print ("$") # feedback that the command finished
    
    # Return stdout, stderr, and return code separately
    return ''.join(stdout_lines), ''.join(stderr_lines), process.returncode

# Made with Bob
