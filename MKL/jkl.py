#!/usr/bin/env

import os
from re import S
import textwrap
import yaml
import time
import jmespath
from typing import Optional
from subp import live_run

class Platform:
    """Represents a Kubernetes platform/cluster."""
    def __init__(self, name):
        self.name = name

class Resource:
    """Base class for Skupper resources with common get() and wait() functionality."""
    
    # Subclasses must define KIND class attribute
    KIND: Optional[str] = None
    
    # Subclasses must set these attributes in __init__
    target: 'Platform | Namespace'
    name: str
    kind: Optional[str] = None
    
    def __init__(self):
        """Initialize resource with kind from class KIND."""
        if self.__class__.KIND is not None:
            self.kind = self.__class__.KIND
    
    def get(self, print_command="always", print_output="always"):
        """Get the current state of this resource."""
        if not isinstance(self.target, (Platform, Namespace)):
            raise ValueError("target must be either a Platform or Namespace instance")
        
        out, err, ret = kubectl(self.target, f"get -o yaml {self.kind} {self.name}",
                               print_command=print_command, print_output=print_output)

        if ret != 0:
            raise Exception(f"Failed to get {self.kind} {self.name}: {err}")
        
        as_yaml = yaml.safe_load(out)
        return out, as_yaml
    
    def delete(self, print_command="always", print_output="always"):
        """Delete this resource from the cluster."""
        if not isinstance(self.target, (Platform, Namespace)):
            raise ValueError("target must be either a Platform or Namespace instance")
        
        out, err, ret = kubectl(self.target, f"delete {self.kind} {self.name}",
                               print_command=print_command, print_output=print_output, checked=False)

        if ret != 0:
            raise Exception(f"Failed to delete {self.kind} {self.name}: {err}")
        
        return out, err, ret
    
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

        print (f"$ # Waiting on {self.__class__.__name__} {self.name}")        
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

class Namespace:
    KIND = "namespace"
    def __init__(self, platform, basename, test_name, test_id, name="") -> None:
        if not isinstance(platform, Platform):
            raise ValueError("platform must be a Platform instance")
        
        self.platform = platform
        self.basename = basename
        self.test_name = test_name
        self.test_id = test_id
        self.short_id = test_id[:4]
        self.tc = TestContext()

        if name == "":
            # platform.name must be on the namespace name, for the case
            # where the user is pointing two 'platforms' to the same 
            # cluster
            name = f"{platform.name}-{test_name}-{basename}-{self.short_id}"
        self.name = name

        kubectl(platform, f"apply", file_contents=f"""
            apiVersion: v1
            kind: Namespace
            metadata:
                name: {name}
                labels:
                    skupper.test.id: {test_id}
                    skupper.test.short_id: {self.short_id}
                    skupper.test.name: {test_name}
                    skupper.test.basename: {basename}
                    skupper.test.platform: {platform.name}
        """)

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

def kubectl(target, command, file_contents="", marker="EOF", print_command="always", print_output="always", checked=True):
    """
    Execute kubectl command using a Platform or Namespace instance.
    
    Args:
        target: Either a Platform instance (for cluster-level operations) or a Namespace instance
        command: The kubectl command to execute
        file_contents: Optional file contents to pipe to kubectl
        marker: EOF marker for heredoc
        print_command: When to print command ("always", "error", "never")
        print_output: When to print output ("always", "error", "never")
    
    Returns:
        tuple: (stdout, stderr, returncode)
    
    Raises:
        ValueError: If target is not a Platform or Namespace instance
    """
    # Extract platform and namespace based on target type
    if isinstance(target, Namespace):
        platform_str = target.platform.name
        namespace_str = target.name
    elif isinstance(target, Platform):
        platform_str = target.name
        namespace_str = ""
    else:
        raise ValueError("target must be either a Platform or Namespace instance")
    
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
    if checked and returncode != 0:
        raise Exception (f"kubectl returned non-zero status {returncode}")
    return stdout, stderr, returncode

class Site(Resource):
    KIND = "site"

    def __init__(self, target, name="", link_access=None, apply=True):
        super().__init__()
        if not isinstance(target, Namespace):
            raise ValueError("target must be a Namespace instance")
        
        self.target = target
        
        if name == "":
            name = f"{target.platform.name}-{target.name}"
        self.name = name
        self.link_access = link_access
        
        if apply:
            self.apply()

    def apply(self):
        """Apply the Site resource configuration to the cluster."""
        site_yaml = {
            "apiVersion": "skupper.io/v2alpha1",
            "kind": "Site",
            "metadata": {
                "name": self.name,
                "namespace": self.target.name
            }
        }

        spec = {}

        if self.link_access is not None:
            spec["linkAccess"] = self.link_access

        site_yaml["spec"] = spec
            
        file_contents = yaml.safe_dump(site_yaml)

        kubectl(self.target, "apply", file_contents=file_contents)

    def link_to(self, to):
        grant = AccessGrant(to.target, "grant")
        o, y = grant.wait(conditions={
            "status.conditions[? type == 'Processed'].status | [0]": "True",
        })

        token = AccessToken(
            self.target,
            "token",
            code=y["status"]["code"],
            ca=y["status"]["ca"],
            url=y["status"]["url"],
        )
        token.wait(conditions={"status.status": "Ready"})

class AccessGrant(Resource):

    KIND = "accessgrant"

    def __init__(self, target, name, apply=True):
        super().__init__()
        if not isinstance(target, Namespace):
            raise ValueError("target must be a Namespace instance")

        self.target = target
        self.name = name
        
        if apply:
            self.apply()

    def apply(self):
        """Apply the AccessGrant resource configuration to the cluster."""
        file_contents = f"""
        apiVersion: skupper.io/v2alpha1
        kind: AccessGrant
        metadata:
            namespace: {self.target.name}
            name: {self.name}
"""
        kubectl(self.target, "apply", file_contents=file_contents)

    
class AccessToken(Resource):
    
    KIND = "accesstoken"
    
    def __init__(self, target, name, code, ca, url, apply=True):
        super().__init__()
        if not isinstance(target, Namespace):
            raise ValueError("target must be a Namespace instance")

        self.target = target
        self.name = name
        self.code = code
        self.ca = ca
        self.url = url
        
        if apply:
            self.apply()

    def apply(self):
        """Apply the AccessToken resource configuration to the cluster."""
        fcontent = yaml.safe_dump(
            {
                "apiVersion": "skupper.io/v2alpha1",
                "kind": "AccessToken",
                "metadata":
                    {"name": self.name},
                "spec":
                    {
                        "code": self.code,
                        "ca": self.ca,
                        "url": self.url,
                    }
                }
        )
        kubectl(self.target, f"apply", file_contents=fcontent)


class KubeResource(Resource):
    """
    Generic Kubernetes resource class that can represent any type of resource.
    
    Unlike other Resource subclasses that have a fixed KIND, KubeResource
    accepts the kind as a parameter, making it flexible for any Kubernetes
    resource type (deployment, statefulset, service, pod, etc.).
    """
    
    def __init__(self, target: 'Platform | Namespace', kind: str, name: str):
        """
        Initialize a generic Kubernetes resource.
        
        Args:
            target: Either a Platform (cluster-level) or Namespace instance
            kind: The Kubernetes resource kind (e.g., 'deployment', 'service', 'pod')
            name: The name of the resource
        """
        super().__init__()
        if not isinstance(target, (Platform, Namespace)):
            raise ValueError("target must be either a Platform or Namespace instance")
        
        self.target = target
        self.kind = kind
        self.name = name


class TestContext:
    """
    A context class that proxies access to an internal dictionary.
    
    Supports both dictionary-style access (context['key']) and
    attribute-style access (context.key), with preference given to
    actual class attributes over dictionary items.
    """
    
    def __init__(self):
        """Initialize with an empty internal dictionary."""
        # Use object.__setattr__ to avoid triggering our custom __setattr__
        object.__setattr__(self, '_data', {})
    
    def __getitem__(self, key):
        """Dictionary-style getter: context['key']"""
        return self._data[key]
    
    def __setitem__(self, key, value):
        """Dictionary-style setter: context['key'] = value"""
        self._data[key] = value
    
    def __delitem__(self, key):
        """Dictionary-style deleter: del context['key']"""
        del self._data[key]
    
    def __contains__(self, key):
        """Support 'in' operator: 'key' in context"""
        return key in self._data
    
    def __iter__(self):
        """Support iteration: for key in context"""
        return iter(self._data)
    
    def __len__(self):
        """Support len(): len(context)"""
        return len(self._data)
    
    def keys(self):
        """Return dictionary keys view"""
        return self._data.keys()
    
    def values(self):
        """Return dictionary values view"""
        return self._data.values()
    
    def items(self):
        """Return dictionary items view"""
        return self._data.items()
    
    def get(self, key, default=None):
        """Get value with optional default"""
        return self._data.get(key, default)
    
    def pop(self, key, *args):
        """Remove and return value for key"""
        return self._data.pop(key, *args)
    
    def clear(self):
        """Remove all items"""
        self._data.clear()
    
    def update(self, *args, **kwargs):
        """Update dictionary with items from another dict or iterable"""
        self._data.update(*args, **kwargs)
    
    def setdefault(self, key, default=None):
        """Set default value if key doesn't exist"""
        return self._data.setdefault(key, default)
    
    def __getattr__(self, name):
        """
        Attribute-style getter: context.key
        
        This is only called when the attribute doesn't exist on the instance.
        Actual attributes (like __class__, _data, etc.) are handled normally.
        """
        try:
            return self._data[name]
        except KeyError:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
    
    def __setattr__(self, name, value):
        """
        Attribute-style setter: context.key = value
        
        Special handling for _data to set it as a real attribute.
        All other attributes are stored in the internal dictionary.
        """
        if name == '_data':
            # Set _data as a real attribute
            object.__setattr__(self, name, value)
        else:
            # Store everything else in the dictionary
            self._data[name] = value
    
    def __delattr__(self, name):
        """Attribute-style deleter: del context.key"""
        if name == '_data':
            raise AttributeError("Cannot delete '_data' attribute")
        try:
            del self._data[name]
        except KeyError:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
    
    def __repr__(self):
        """String representation showing the internal dictionary."""
        return f"{type(self).__name__}({self._data!r})"

class Connector(Resource):
    KIND = "connector"

    def __init__(self, target, name, port: int, host = None, selector = None, apply=True):
        super().__init__()
        if not isinstance(target, Namespace):
            raise ValueError("target must be a Namespace instance")
        
        self.target = target
        
        if name == "":
            name = f"{target.platform.name}-{target.name}"
        self.name = name
        self.port = port
        self.host = host
        self.selector = selector
        
        if apply:
            self.apply()

    def apply(self):
        """Apply the Connector resource configuration to the cluster."""
        connector_yaml = {
            "apiVersion": "skupper.io/v2alpha1",
            "kind": "Connector",
            "metadata": {
                "name": self.name,
                "namespace": self.target.name
            },
            "spec": {
                "port": self.port,
                "routingKey": f"{self.name}",
                "type": "tcp",
            }
        }

        if self.host is not None:
            connector_yaml["spec"]["host"] = self.host
        if self.selector is not None:
            connector_yaml["spec"]["selector"] = self.selector
        
        file_contents = yaml.safe_dump(connector_yaml)

        kubectl(self.target, "apply", file_contents=file_contents)

class MultiKeyListener(Resource):
    KIND = "multikeylistener"

    def __init__(self, target, name, port: int, strategy, apply=True):
        super().__init__()
        if not isinstance(target, Namespace):
            raise ValueError("target must be a Namespace instance")
        
        self.target = target
        
        if name == "":
            name = f"{target.platform.name}-{target.name}"
        self.name = name
        self.port = port
        self.strategy = strategy
        
        if apply:
            self.apply()

    def apply(self):
        """Apply the MultiKeyListener resource configuration to the cluster."""
        mkl_yaml = {
            "apiVersion": "skupper.io/v2alpha1",
            "kind": "MultiKeyListener",
            "metadata": {
                "name": self.name,
                "namespace": self.target.name
            },
            "spec": {
                "host": self.name,
                "port": self.port
            }
        }

        spec = {}

        mkl_yaml["spec"]["strategy"] = self.strategy
            
        file_contents = yaml.safe_dump(mkl_yaml)

        kubectl(self.target, "apply", file_contents=file_contents)