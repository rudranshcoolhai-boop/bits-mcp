from bits.recipe import recipe


@recipe
def dues(erp, swd):
    """What is owed on the ERP and the deposits SWD has recorded."""
    account, deposits = erp.open("Account Inquiry"), swd.open("Dues")
    return {"ERP": account.table("Total Due"), "SWD deposits": deposits.table("AMOUNT")}
