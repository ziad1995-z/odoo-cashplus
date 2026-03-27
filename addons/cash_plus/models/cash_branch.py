from odoo import models, fields


class CashBranch(models.Model):
    _name = 'cash.branch'
    _description = 'Cash Plus Branch (Caisse)'

    name = fields.Char(required=True)

    shift_mode = fields.Selection(
        [('single', 'Single employee (full day)'), ('two_shifts', 'Two employees (first/second half)')],
        required=True,
        default='single',
    )

    single_user_id = fields.Many2one('res.users', string='Employee (full day)')
    first_user_id = fields.Many2one('res.users', string='Employee (first half)')
    second_user_id = fields.Many2one('res.users', string='Employee (second half)')

