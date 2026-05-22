#!/usr/bin/env

import os
from re import S
import textwrap
import yaml
import time
import jmespath
from subp import live_run

class Namespace:
    GET_NAME= "namespace"
    def __init__(self, platform, basename, test_name, test_id, name="") -> None:
        self.platform = platform
        self.test_id = test_id
        self.short_id = test_id[:4]

        if name == "":
            name = f"{platform}-{test_name}-{basename}-{self.short_id}"
        self.name = name

        kubectl ("", f"apply", platform=platform, file_contents=f"""
            apiVersion: v1
            kind: Namespace
            metadata:
                name: {name}
                labels:
                    skupper.test.id: {test_id}
                    skupper.test.short_id: {self.short_id}
        """)
    
    @staticmethod
    def get_plat_ns(namespace, platform=None):
        """
        Extract platform and namespace string from input.
        
        Args:
            namespace: Either a string namespace name or a Namespace instance
            platform: Platform name (required if namespace is a string, ignored if namespace is Namespace instance)
        
        Returns:
            tuple: (platform_str, namespace_str)
        
        Raises:
            ValueError: If neither Namespace instance nor (string namespace + platform) is provided
        """
        if isinstance(namespace, Namespace):
            platform_str = namespace.platform
            namespace_str = namespace.name
        elif isinstance(namespace, str):
            if platform is None:
                raise ValueError("platform parameter is required when namespace is a string")
            platform_str = platform
            namespace_str = namespace
        else:
            raise ValueError("namespace must be either a string or a Namespace instance")
        
        return platform_str, namespace_str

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

def kubectl (namespace, command, platform=None, file_contents="", marker="EOF", print_command="always", print_output="always"):
    """
    Execute kubectl command with flexible namespace/platform handling.
    
    Args:
        namespace: Either a string namespace name or a Namespace instance
        command: The kubectl command to execute
        platform: Platform name (required if namespace is a string, ignored if namespace is Namespace instance)
        file_contents: Optional file contents to pipe to kubectl
        marker: EOF marker for heredoc
        print_command: When to print command ("always", "error", "never")
        print_output: When to print output ("always", "error", "never")
    
    Returns:
        tuple: (stdout, stderr, returncode)
    
    Raises:
        ValueError: If neither Namespace instance nor (string namespace + platform) is provided
    """
    # Extract platform and namespace string based on input type
    platform_str, namespace_str = Namespace.get_plat_ns(namespace, platform)
    
    # Build kubectl command
    cmd = f"kubectl --kubeconfig ${platform_str}"
    if namespace_str != "":
        cmd += f" -n {namespace_str}"
    cmd += f" {command}"
    if file_contents != "":
        file_contents = textwrap.dedent(file_contents)
        cmd += f""" -f - <<{marker}
{file_contents}
{marker}
"""
    
    # Execute the command and capture output in real-time
    stdout, stderr, returncode = live_run(cmd, print_command, print_output)
    return stdout, stderr, returncode


def check_ns (platform, namespace):
    out, err, ret = kubectl ("", f"get ns {namespace}", platform=platform, print_command="error", print_output="error")
    if ret!= 0:
        if err.find("not found") != -1:
            out, err, ret = kubectl (namespace, f"create ns {namespace}", platform=platform)
            if ret!= 0:
                raise Exception (f"Failed to create namespace {namespace}")
    return out, err, ret
    

class Site:
    GET_NAME = "site"

    def __init__ (self, namespace, platform="", name="", link_access=None):
        platform, namespace = Namespace.get_plat_ns (namespace, platform)
        if name == "":
            name = f"{platform}-{namespace}"

        self.namespace = namespace
        self.platform = platform
        self.name = name

        site_yaml = {
            "apiVersion": "skupper.io/v2alpha1",
            "kind": "Site",
            "metadata": {
                "name": name,
                "namespace": namespace
            }
        }

        spec = {}

        if link_access is not None:
            spec["linkAccess"] = link_access

        site_yaml["spec"] = spec
            
        file_contents = yaml.safe_dump(site_yaml)

        kubectl (namespace, "apply", platform=platform, file_contents=file_contents)

    def link_to (self, to: Site):
        grant = AccessGrant(to.namespace, "grant", platform=to.platform)
        o, y = grant.wait(conditions={
            "status.conditions[? type == 'Processed'].status | [0]": "True",
        })

        token = AccessToken (
            self.namespace, 
            "token", 
            platform=self.platform,
            code = y["status"]["code"],
            ca = y["status"]["ca"],
            url = y["status"]["url"],
        )

class AccessGrant:

    GET_NAME = "accessgrant"

    def __init__ (self, namespace, name, platform=""):
        platform, namespace = Namespace.get_plat_ns (namespace, platform)

        self.namespace = namespace
        self.name = name
        self.platform = platform

        file_contents = f"""
        apiVersion: skupper.io/v2alpha1
        kind: AccessGrant
        metadata:
            namespace: {namespace}
            name: {name}
"""  
        kubectl (namespace, "apply", file_contents=file_contents, platform=platform)

    def get (self, **kwargs):
        return get (self.namespace, AccessGrant, self.name, self.platform, **kwargs)
    
    def wait(self, delay=10, max=60, conditions=None, print_command=None, print_output=None, **kwargs):
        """
        Wait for conditions to be met on the resource.
        
        Args:
            delay: Seconds to wait between retries (default 10)
            max: Maximum number of retries (default 60)
            conditions: Dictionary of JMESPath queries (keys) and expected values (values)
            print_command: When to print command ("always", "error", "never"). If not provided, uses "always" on first attempt, "never" on others
            print_output: When to print output ("always", "error", "never"). If not provided, uses "error" on first attempt, "never" on others
            **kwargs: Additional arguments to pass to get()
        
        Returns:
            tuple: (out, yaml) from get() when conditions are met
        
        Raises:
            Exception: If max retries are reached without conditions being met
        """
        if conditions is None:
            conditions = {}
        
        # Check if print arguments were explicitly provided
        explicit_print_command = print_command is not None
        explicit_print_output = print_output is not None
        
        for attempt in range(max):
            # Determine print settings for this attempt
            if not explicit_print_command:
                current_print_command = "always" if attempt == 0 else "never"
            else:
                current_print_command = print_command
                
            if not explicit_print_output:
                current_print_output = "error" if attempt == 0 else "never"
            else:
                current_print_output = print_output
            
            try:
                # Try to get the resource
                out, as_yaml = self.get(print_command=current_print_command, print_output=current_print_output, **kwargs)
                
                # Check all conditions
                unmet_conditions = {}
                all_met = True
                
                for jmes_query, expected_value in conditions.items():
                    actual_value = jmespath.search(jmes_query, as_yaml)
                    if actual_value != expected_value:
                        all_met = False
                        unmet_conditions[jmes_query] = {
                            "expected": expected_value,
                            "actual": actual_value
                        }
                
                if all_met:
                    # All conditions met, print output and return the results
                    print(out)
                    return out, as_yaml
                else:
                    # Print unmet conditions
                    print(f"Attempt {attempt + 1}/{max}: Conditions not met:")
                    for query, values in unmet_conditions.items():
                        print(f"  {query}: expected={values['expected']}, actual={values['actual']}")
                    
            except Exception as e:
                # Print exception and continue
                print(f"Attempt {attempt + 1}/{max}: Exception occurred: {e}")
            
            # Wait before next attempt (unless this was the last attempt)
            if attempt < max - 1:
                time.sleep(delay)
        
        # Max retries reached
        raise Exception(f"Max retries ({max}) reached without conditions being met")


def get (namespace, clazz, name, platform="", print_command="always", print_output="always"):
    
    out, err, ret = kubectl (namespace, f"get -o yaml {clazz.GET_NAME} {name}", platform=platform, print_command=print_command, print_output=print_output)

    if ret != 0:
        raise Exception(f"Failed to get {clazz.GET_NAME} {name}: {err}")
    
    as_yaml = yaml.safe_load(out)

    return out, as_yaml

    
class AccessToken:
    def __init__ (self, namespace, name, platform, code, ca, url):
        namespace, platform = Namespace.get_plat_ns (platform, namespace)

        self.namespace = namespace
        self.name = name
        self.platform = platform
        self.code = code
        self.ca = ca
        self.url = url

        fcontent = yaml.safe_dump (
            {
                "apiVersion": "skupper.io/v2alpha1", 
                "kind": "AccessToken", 
                "metadata": 
                    {"name": name}, 
                "spec": 
                    {
                        "code": code, 
                        "ca": ca,
                        "url": url,
                    }    
                }
        )
        
        kubectl (namespace, f"apply", file_contents=fcontent, platform=platform)

        

