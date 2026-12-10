.. KG-Microbe documentation master file, created by
   sphinx-quickstart on Tue Jan  5 08:38:35 2021.
   You can adapt this file completely to your liking, but it should at least
   contain the root `toctree` directive.

KG-Microbe documentation
======================================

.. toctree::
   :maxdepth: 3
   :caption: Contents:

   static/intro.md
   
   modules

   sources/index.md


BacDive material-label identifiers
==================================

KG-Microbe assigns provenance identifiers to exact material spellings in its
BacDive input. The prefix ``bacdive.material-label`` expands to
``https://kghub.org/kg-microbe/index.html#bacdive.material-label:``.
The local identifier is the original label encoded as UTF-8. ASCII letters,
digits and ``-._~`` are literal. Every other byte is encoded as a percent sign
and two uppercase hexadecimal digits. Case, whitespace and Unicode spelling
are significant. For example, ``%28-%29-quinic%20acid`` identifies the source
spelling ``(-)-quinic acid``.

The fragment is decoded in your browser. A well-formed spelling can be decoded
independently of its presence in a particular inventory. BacDive strain
accessions identify records in BacDive. Chemical endpoints and reviewed MIM
identifiers each require their own evidence.

.. raw:: html

   <p id="bacdive-material-label-result" hidden></p>
   <script defer src="_static/bacdive-material-label.js"></script>


Indices and tables
==================

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
