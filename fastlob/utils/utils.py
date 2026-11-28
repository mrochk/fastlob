'''Global utility functions.'''

import time
from numbers import Number
from decimal import Decimal, InvalidOperation, getcontext

from fastlob.consts import DECIMAL_PRECISION_PRICE, DECIMAL_PRECISION_QTY
from fastlob.consts.consts import ENV_DECIMAL_PRECISION_PRICE, ENV_DECIMAL_PRECISION_QTY

def todecimal_price(price: Number | str) -> Decimal:
    '''Wrapper around the Decimal constructor to properly round numbers to user defined precision.'''

    return _todecimal(price, DECIMAL_PRECISION_PRICE)

def todecimal_quantity(quantity: Number | str) -> Decimal:
    '''Wrapper around the Decimal constructor to properly round numbers to user defined precision.'''

    return _todecimal(quantity, DECIMAL_PRECISION_QTY)

def _todecimal(price: Number | str, precision: int) -> Decimal:
    '''Wrapper around the Decimal constructor to properly round numbers to user defined precision.'''

    if not isinstance(price, Number | str): raise TypeError('invalid type to be converted to decimal')

    exp = Decimal(f'0.{"0"*precision}')

    try: dec = Decimal.from_float(price) if isinstance(price, float) else Decimal(price)
    except InvalidOperation: raise ValueError(f'{price} is not a valid number') from None

    if not dec.is_finite(): raise ValueError(f'{price} is not a finite number')

    try: return dec.quantize(exp)
    except InvalidOperation:
        raise ValueError(
            f'{price} does not fit with a decimal precision of {precision}: the integer part plus the {precision} '
            f'decimals must not exceed {getcontext().prec} digits. Lower the precision using the '
            f'{ENV_DECIMAL_PRECISION_PRICE} / {ENV_DECIMAL_PRECISION_QTY} environment variables.') from None

def zero():
    '''Decimal('0')'''

    return Decimal('0')

def time_asint() -> int:
    '''int(time.time())'''

    return int(time.time())
