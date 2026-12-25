"""Fuel prices for the combustion-car comparison.

``core``   - the cascade: which published price a charge is compared with
             (``resolve``), the cache of prices and the source interface.
``fx``     - ECB euro reference rates for prices in another currency.
``schema`` - the safety copy before the tables are added and the check after.

Nothing in ``resolve`` touches the network; prices and rates come in only
through the fetch loops of the sources.
"""
