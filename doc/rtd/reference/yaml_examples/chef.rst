.. _cce-chef:

Install and run Chef recipes
****************************

This example file automatically installs the Chef client and runs a list of
recipes when the instance boots for the first time. It should be passed as user
data when starting the instance.

For a full list of accepted keys, refer to the :ref:`Chef module <mod_cc_chef>`
schema.

Example 1
=========

.. literalinclude:: ../../../module-docs/cc_chef/example1.yaml
   :language: yaml
   :linenos:

Example 2
=========

.. code-block:: yaml

    #cloud-config
    chef:
      chef_license: accept
      encrypted_data_bag_secret: /etc/chef/encrypted_data_bag_secret
      environment: production
      force_install: false
      initial_attributes:
        apache:
          prefork: {maxclients: 100}
          keepalive: false
      install_type: omnibus
      chef_license_key: <your-chef-license-key>
      node_name: your-node-name
      omnibus_url: https://www.chef.io/chef/install.sh
      omnibus_version: 12.3.0
      run_list: ['recipe[apache2]', 'role[db]']
      server_url: https://chef.yourorg.com
      validation_name: yourorg-validator
      validation_cert: |
        -----BEGIN RSA PRIVATE KEY-----
        YOUR-ORGS-VALIDATION-KEY-HERE
        -----END RSA PRIVATE KEY-----

.. note::
   - ``chef_license``: Valid values are 'accept' and 'accept-no-persist'.
   - ``install_type``: Valid values are 'gems' and 'omnibus'. If
     ``install_type`` is 'omnibus', pass pinned version string to the install
     script via ``omnibus_version``, and change the url to download via
     ``omnibus_url``.
   - ``chef_license_key``: Chef license key, needed to download Chef for
     ``omnibus`` installs, unless ``omnibus_url`` carries a ``license_id``.
   - ``force_install``: (boolean) run ``install_type`` code even if
     ``chef-client`` appears to be already installed.
   - If ``validation_cert``'s value is "system" then it is expected that the
     file already exists on the system.
   - If encrypted data bags are used, the client needs to have a secrets file
     configured to decrypt them

.. LINKS
.. _chef: http://www.chef.io/chef/

