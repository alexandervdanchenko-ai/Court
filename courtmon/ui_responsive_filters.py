"""Responsive registry filters: same controls/signals, wrapping without hiding."""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLayout, QSizePolicy, QWidget


class _FilterFlow(QLayout):
    """Height-for-width layout: each labelled field is an indivisible group.

    Its minimum width is the largest single group, not the sum of all groups.
    The available width controls row breaks; no widget is recreated or hidden.
    """
    def __init__(self,parent=None):
        super().__init__(parent)
        self._items=[]
        self.setContentsMargins(8,6,8,6)
        self.setSpacing(6)

    def addItem(self,item):
        self._items.append(item)
        self.invalidate()

    def count(self):return len(self._items)
    def itemAt(self,index):return self._items[index] if 0<=index<len(self._items) else None
    def takeAt(self,index):
        if 0<=index<len(self._items):
            item=self._items.pop(index);self.invalidate();return item
        return None

    def expandingDirections(self):return Qt.Orientation.Horizontal
    def hasHeightForWidth(self):return True

    def minimumSize(self):
        margins=self.contentsMargins()
        width=max((i.minimumSize().width() for i in self._items),default=0)
        height=max((i.minimumSize().height() for i in self._items),default=0)
        return QSize(width+margins.left()+margins.right(),height+margins.top()+margins.bottom())

    def sizeHint(self):
        margins=self.contentsMargins()
        width=sum(i.sizeHint().width() for i in self._items)+self.spacing()*max(0,self.count()-1)
        height=max((i.sizeHint().height() for i in self._items),default=0)
        return QSize(width+margins.left()+margins.right(),height+margins.top()+margins.bottom())

    def heightForWidth(self,width):
        return self._arrange(QRect(0,0,width,0),False)

    def setGeometry(self,rect):
        super().setGeometry(rect)
        self._arrange(rect,True)

    def _arrange(self,rect,place):
        margins=self.contentsMargins()
        left=rect.x()+margins.left();top=rect.y()+margins.top()
        available=max(1,rect.width()-margins.left()-margins.right())
        gap=max(0,self.spacing())
        rows=[];row=[];used=0
        for item in self._items:
            # Preferred rather than longest option text; popup still shows
            # full options and selected value is accessible through tooltip.
            width=min(available,max(item.minimumSize().width(),item.sizeHint().width()))
            height=max(item.minimumSize().height(),item.sizeHint().height())
            if row and used+gap+width>available:
                rows.append(row);row=[];used=0
            if row:used+=gap
            row.append((item,width,height));used+=width
        if row:rows.append(row)
        y=top
        for row in rows:
            h=max(r[2] for r in row)
            extra=max(0,available-sum(r[1] for r in row)-gap*(len(row)-1))
            share,rest=divmod(extra,len(row))
            x=left
            for index,(item,width,_) in enumerate(row):
                w=width+share+int(index<rest)
                if place:item.setGeometry(QRect(x,y,w,h))
                x+=w+gap
            y+=h+gap
        if rows:y-=gap
        return y-rect.y()+margins.bottom()


class ResponsiveFilterBar(QWidget):
    def __init__(self,fields,parent=None):
        super().__init__(parent)
        self.setObjectName("responsiveCaseFilters")
        layout=_FilterFlow(self)
        self.groups=[]
        for label,control in fields:
            group=QWidget(self)
            h=QHBoxLayout(group);h.setContentsMargins(0,0,0,0);h.setSpacing(4)
            caption=QLabel(label,group);caption.setBuddy(control)
            control.setAccessibleName(label.rstrip(":"))
            if isinstance(control,QComboBox):
                original=control.toolTip()
                def tooltip(text,combo=control,base=original):
                    combo.setToolTip((base+"\n" if base else "")+text)
                control.currentTextChanged.connect(tooltip)
                tooltip(control.currentText())
            control.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
            h.addWidget(caption);h.addWidget(control,1)
            layout.addWidget(group);self.groups.append(group)
        policy=QSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
        policy.setHeightForWidth(True);self.setSizePolicy(policy)
