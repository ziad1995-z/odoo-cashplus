{
    'name': 'Cash Plus',
    'version': '1.0',
    'depends': ['base'],
    'data': [
        'security/ir.model.access.csv',
        'security/cash_security.xml',
        'security/cash_groups.xml',
        'views/cash_views.xml',
        'views/cash_branch_views.xml',
    ],
    'installable': True,
}