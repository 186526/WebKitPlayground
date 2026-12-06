#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>

// 设备上的 iOS SDK 没有 Preferences.framework 头，这里只声明实测存在的接口。
// 判据：加载 Preferences.framework 后 objc_getClassList 枚举 19836 个类，
// 其中 PS 前缀 219 个；下面这些类与方法都在该名单里。
// PSGroupCell、PSButtonCell、PSStaticTextCell、PSTitleValueCell、PSEditTextCell、
// PSSwitchCell、PSMultiValueSpecifier、PSChildPaneSpecifier 这些类在 16.1 上不存在，
// 不要声明它们的 @interface。它们作为 PSSpecifier 的 cell 参数枚举值仍然有效，
// 取值见 WKOPrefsModel.m 的 WKOCell 枚举。

@interface PSSpecifier : NSObject

+ (instancetype)groupSpecifierWithName:(NSString *)name;
+ (instancetype)emptyGroupSpecifier;
+ (instancetype)preferenceSpecifierNamed:(NSString *)name
                                  target:(id)target
                                     set:(SEL)set
                                     get:(SEL)get
                                  detail:(Class)detail
                                    cell:(int)cell
                                    edit:(int)edit;

- (NSString *)name;
- (void)setName:(NSString *)name;
- (int)cellType;
- (void)setCellType:(int)cellType;
- (void)setProperty:(id)value forKey:(NSString *)key;
- (id)propertyForKey:(NSString *)key;
- (void)setTarget:(id)target;
- (id)target;
- (void)setButtonAction:(SEL)action;
- (Class)detailControllerClass;
- (void)setDetailControllerClass:(Class)detailControllerClass;
- (SEL)buttonAction;

@end

@interface PSTableCell : UITableViewCell
- (instancetype)initWithStyle:(NSInteger)style
              reuseIdentifier:(NSString *)reuseIdentifier
                    specifier:(PSSpecifier *)specifier;
- (void)refreshCellContentsWithSpecifier:(PSSpecifier *)specifier;
- (void)setSpecifier:(PSSpecifier *)specifier;
- (PSSpecifier *)specifier;
- (void)setValue:(id)value;
- (id)value;
- (UILabel *)titleLabel;
- (UILabel *)valueLabel;
@end

@interface PSEditableTableCell : PSTableCell
- (UITextField *)textField;
- (void)setPlaceholderText:(NSString *)placeholder;
- (id)value;
- (void)setValue:(id)value;
@end

@interface PSViewController : UIViewController
@end

@interface PSListController : PSViewController
- (NSArray *)specifiers;
- (void)setSpecifiers:(NSArray *)specifiers;
- (void)setSpecifier:(PSSpecifier *)specifier;
- (void)reloadSpecifiers;
- (void)reloadSpecifier:(PSSpecifier *)specifier;
- (PSSpecifier *)specifierForID:(NSString *)identifier;
- (PSSpecifier *)specifierAtIndexPath:(NSIndexPath *)indexPath;
- (UITableView *)table;
- (id)controllerForSpecifier:(PSSpecifier *)specifier;
- (void)pushController:(UIViewController *)controller animate:(BOOL)animate;
- (UITableViewCell *)tableView:(UITableView *)tableView cellForRowAtIndexPath:(NSIndexPath *)indexPath;
- (void)performButtonActionForSpecifier:(PSSpecifier *)specifier;
@end
