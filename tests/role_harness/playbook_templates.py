"""Static ansible-runner inputs rendered by the role harness.

``RoleHarness`` writes these templates into each test's private data directory
before invoking ansible-runner. The inventory pins localhost execution to the
current Python interpreter, and the wrapper playbook imports the collection role
selected by the test.
"""

INVENTORY = "localhost ansible_connection=local ansible_python_interpreter={python}\n"

WRAPPER_PLAYBOOK = """---
- hosts: localhost
  connection: local
  gather_facts: false
  tasks:
    - ansible.builtin.import_role:
        name: "{{ role_under_test }}"
__ROLE_OPTIONS____OUTCOME_TASK__"""
