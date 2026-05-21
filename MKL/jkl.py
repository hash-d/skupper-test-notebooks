#!/usr/bin/env

import os
from subp import live_run

def verify_env (targets):
    """
    Verify targets.  For now, kube-specific.  Ensures that
    the variables are set.

    In the future:
    - First, ensure they're good kubeconfigs
    - Then add non-kube options (ansible inventory, for example)
    """
    for t in targets.split():
        if t not in os.environ:
            raise Exception (f"Variable {t} is not set on the environment")
        print (f"Platform: {t}")

class Site:
    def __init__ (self, platform, namespace):
        pass

def kubectl (platform, namespace, command, file_contents="", marker="EOF", print_command="always", print_output="always"):
    cmd = f"kubectl --kubeconfig ${platform}"
    if namespace != "":
        cmd += f" -n {namespace}"
    cmd += f" {command}"
    if file_contents != "":
        cmd += f""" -f - <<{marker}
{file_contents}
{marker}
"""
    
    # Execute the command and capture output in real-time
    stdout, stderr, returncode = live_run(cmd, print_command, print_output)
    return stdout, stderr, returncode


def check_ns (platform, namespace):
    out, err, ret = kubectl (platform, "", f"get ns {namespace}", print_command="error", print_output="error")
    if ret!= 0:
        if err.find("not found") != -1:
            out, err, ret = kubectl (platform, namespace, f"create ns {namespace}")
            if ret!= 0:
                raise Exception (f"Failed to create namespace {namespace}")
    return out, err, ret
    

def site (platform, namespace, name=""):
    check_ns (platform, namespace)
    if name == "":
        name = f"{platform}-{namespace}"
    kubectl (platform, namespace, "apply", f"""
apiVersion: skupper.io/v2alpha1
kind: Site
metadata:
  
  name: {name}
  namespace:  {namespace}
""")
