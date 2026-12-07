.. _datasource_maas:

MAAS
****

The MAAS datasource reads configuration supplied by
`Metal as a Service (MAAS)`_. It retrieves user-data, vendor-data, and
meta-data from the MAAS metadata service.

Configuration
=============

The following configuration can be set for the datasource in system
configuration (in :file:`/etc/cloud/cloud.cfg` or
:file:`/etc/cloud/cloud.cfg.d/`).

``metadata_url``
  The base URL of the MAAS metadata service. ``Cloud-init`` appends the
  metadata API version and resource paths to this URL. This setting is
  required unless a local MAAS seed directory is available.

``consumer_key``, ``token_key``, and ``token_secret``
  OAuth credentials used to authenticate metadata requests. These three
  settings must either all be set or all be omitted. If they are omitted,
  requests are not signed with OAuth.

``consumer_secret``
  An optional OAuth consumer secret. The default is an empty string.

``max_wait``
  The maximum time in seconds to wait for the metadata service.
  Default: 120.

``timeout``
  The timeout in seconds for each request while waiting for the metadata
  service. Default: 50.

Example configuration
---------------------

.. code-block:: yaml

   datasource:
     MAAS:
       metadata_url: https://maas.example.com/MAAS/metadata
       consumer_key: <consumer-key>
       token_key: <token-key>
       token_secret: <token-secret>

Metadata
========

``Cloud-init`` uses version ``2012-03-01`` of the MAAS metadata API. It reads
the following required resources:

* ``meta-data/instance-id``
* ``meta-data/local-hostname``

It also reads the following optional resources:

* ``meta-data/public-keys``
* ``meta-data/vendor-data``
* ``user-data``

.. _Metal as a Service (MAAS): https://maas.io/docs
